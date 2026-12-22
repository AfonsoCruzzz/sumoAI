# environment/environment_agent.py
"""EnvironmentAgent: ÚNICO agente autorizado a comunicar com o TraCI.

Responsabilidades:
- Gerir o ciclo de simulação SUMO e o gerador de tráfego
- Enviar `env_update` (sem dupla contagem, com `emergency_dist`, `base_tt`, `is_peak`)
- Enviar `vehicle_perception` para cada VehicleAgent
- Receber e aplicar `set_light_state` (com Safety Layer e `complex_state` G/g)
- Receber e aplicar `vehicle_command` (GLOSA / Zona de Dilema)
- Receber e aplicar `disruption_command` (traveltime_updates / reroute_edges)
- Gravar CSVs limpos em `outputs/` e opcionalmente um trace JSONL para o Dashboard
"""
import asyncio
import csv
import json
import os
import random

import traci
from spade import agent, behaviour, message
from spade.template import Template

from agents.vehicle_agent import EmergencyVehicleAgent, VehicleAgent
from config import (
    AGENT_PASSWORD,
    COMFORT_DECEL,
    EMERGENCY_CSV,
    GLOBAL_CSV,
    HARSH_BRAKE_THRESHOLD,
    SAFETY_CSV,
    SIM_MAX_STEPS,
    SLOWDOWN_DURATION_S,
    STEP_SLEEP,
    SUMO_BINARY,
    SUMO_CONFIG,
    TRACE_FILE,
    TRIPS_CSV,
    XMPP_DOMAIN,
    ensure_output_dir,
    resolve_sumo_binary,
)


class EnvironmentAgent(agent.Agent):
    def __init__(self, jid, password, tls_ids, traffic_generator=None, *args, **kwargs):
        super().__init__(jid, password, *args, **kwargs)
        self.sumocfg = SUMO_CONFIG
        self.tls_ids = list(tls_ids)
        self.vehicle_agents: dict[str, VehicleAgent] = {}
        self._sumo_started = False
        self.last_step_vehicles: dict[str, set[str]] = {}
        self.index_orientations: dict[str, dict[int, str]] = {tid: {} for tid in self.tls_ids}
        self.traffic_generator = traffic_generator
        self.step_count = 0
        self.vehicle_tracker: dict[str, dict] = {}
        self._pending_vehicle_cmds: list[dict] = []
        self._pending_disruption_cmds: list[dict] = []

        ensure_output_dir()
        self.global_csv = GLOBAL_CSV
        self.trips_csv = TRIPS_CSV
        self.emergency_csv = EMERGENCY_CSV
        self.safety_csv = SAFETY_CSV
        self.trace_fp = None
        self._init_csvs()

    def _init_csvs(self):
        with open(self.global_csv, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([
                "Step", "Total_Cars", "Avg_Speed_m_s",
                "Total_Waiting_Time", "Total_CO2_mg", "Halting_Vehicles",
                "Collisions", "Harsh_Brakes",
            ])
        with open(self.emergency_csv, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([
                "VehicleID", "Duration_s", "Waiting_Time_s",
                "Route_Length_m", "Avg_Speed_m_s", "Arrival_Step",
            ])
        with open(self.trips_csv, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([
                "VehicleID", "Type", "Duration_s",
                "Waiting_Time_s", "Route_Length_m", "Arrival_Step",
            ])
        with open(self.safety_csv, "w", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([
                "Step", "Type", "VehicleID", "OtherID", "Value", "X", "Y", "Lane",
            ])

    def _record_safety_event(self, ev_type: str, vid: str, other_id: str, value: float, x: float, y: float, lane: str) -> dict:
        with open(self.safety_csv, "a", newline="", encoding="utf-8") as f:
            csv.writer(f).writerow([
                self.step_count, ev_type, vid, other_id, f"{value:.2f}",
                f"{x:.2f}", f"{y:.2f}", lane,
            ])
        return {
            "type": ev_type,
            "veh": vid,
            "other": other_id,
            "val": round(value, 2),
            "x": round(x, 2),
            "y": round(y, 2),
            "lane": lane,
        }

    def _detect_collisions_and_teleports(self) -> list[dict]:
        events = []
        try:
            for col in traci.simulation.getCollisions():
                x, y = 0.0, 0.0
                try:
                    x, y = traci.vehicle.getPosition(col.collider)
                except traci.TraCIException:
                    pass
                print(f"[⚠️ COLISÃO] step={self.step_count}: {col.collider} vs {col.victim} em {col.lane}")
                events.append(self._record_safety_event(
                    "collision", col.collider, col.victim,
                    float(getattr(col, "colliderSpeed", 0.0)), x, y, col.lane,
                ))
        except traci.TraCIException:
            pass
        try:
            for vid in traci.simulation.getStartingTeleportIDList():
                x, y, lane = 0.0, 0.0, ""
                try:
                    x, y = traci.vehicle.getPosition(vid)
                    lane = traci.vehicle.getLaneID(vid)
                except traci.TraCIException:
                    pass
                print(f"[⚠️ TELEPORT] step={self.step_count}: {vid} em {lane}")
                events.append(self._record_safety_event("teleport", vid, "", 0.0, x, y, lane))
        except traci.TraCIException:
            pass
        return events

    def _apply_vehicle_commands(self):
        while self._pending_vehicle_cmds:
            cmd = self._pending_vehicle_cmds.pop(0)
            vid = cmd.get("veh_id")
            action = cmd.get("action")
            if not vid:
                continue
            try:
                if action == "slow_down":
                    speed = float(cmd.get("speed", 6.0))
                    dur = float(cmd.get("duration", SLOWDOWN_DURATION_S))
                    traci.vehicle.slowDown(vid, speed, dur)
                elif action == "set_speed":
                    traci.vehicle.setSpeed(vid, float(cmd.get("speed", -1.0)))
            except traci.TraCIException:
                pass

    def _apply_disruption_commands(self):
        while self._pending_disruption_cmds:
            cmd = self._pending_disruption_cmds.pop(0)
            for edge, cost in (cmd.get("traveltime_updates") or {}).items():
                try:
                    traci.edge.adaptTraveltime(edge, float(cost))
                except traci.TraCIException:
                    pass
            reroute_edges = cmd.get("reroute_edges") or []
            if reroute_edges:
                problem_map = {p["edge"]: float(p["penalty"]) for p in reroute_edges}
                bad_ids = set(problem_map.keys())
                for vid in traci.vehicle.getIDList():
                    try:
                        route = traci.vehicle.getRoute(vid)
                        idx = traci.vehicle.getRouteIndex(vid)
                        intersect = bad_ids.intersection(route[idx + 1 :])
                        if not intersect:
                            continue
                        v_type = traci.vehicle.getTypeID(vid)
                        if v_type == "emergency":
                            if max(problem_map[e] for e in intersect) > 150.0:
                                for bad in intersect:
                                    traci.vehicle.setAdaptedTraveltime(vid, bad, 10000.0)
                                traci.vehicle.rerouteTraveltime(vid, current=True)
                        else:
                            for bad in intersect:
                                traci.vehicle.setAdaptedTraveltime(vid, bad, problem_map[bad])
                            if random.random() < 0.8:
                                traci.vehicle.rerouteTraveltime(vid, current=True)
                    except traci.TraCIException:
                        continue

    class RunSimulationBehaviour(behaviour.CyclicBehaviour):
        async def on_start(self):
            print("[ENV] A iniciar SUMO...")
            sumo_cmd = resolve_sumo_binary(SUMO_BINARY)
            traci.start([
                sumo_cmd, "-c", self.agent.sumocfg,
                "--start",
                "--no-step-log",
                "--collision.action", "warn",
                "--collision.check-junctions", "true",
                "--time-to-teleport", "300",
            ])
            for tls_id in self.agent.tls_ids:
                num_links = len(traci.trafficlight.getControlledLinks(tls_id))
                traci.trafficlight.setRedYellowGreenState(tls_id, "r" * num_links)
            self.agent._sumo_started = True
            self.step = 0
            if TRACE_FILE:
                ensure_output_dir()
                self.agent.trace_fp = open(TRACE_FILE, "w", encoding="utf-8")

        async def run(self):
            await asyncio.sleep(STEP_SLEEP)
            if not self.agent._sumo_started:
                return

            # Aplicar comandos pendentes antes do step físico (ÚNICO ponto de escrita TraCI)
            self.agent._apply_vehicle_commands()
            self.agent._apply_disruption_commands()

            if self.agent.traffic_generator:
                self.agent.traffic_generator.step()

            try:
                traci.simulationStep()
            except traci.TraCIException:
                self.kill()
                return

            self.step += 1
            self.agent.step_count = self.step
            current_time = traci.simulation.getTime()

            # Criar agentes para novos veículos
            for vid in traci.simulation.getDepartedIDList():
                if vid not in self.agent.vehicle_agents:
                    safe_vid = vid.replace(".", "_")
                    v_jid = f"car_{safe_vid}@{XMPP_DOMAIN}"
                    v_type = traci.vehicle.getTypeID(vid)
                    cls = EmergencyVehicleAgent if v_type == "emergency" else VehicleAgent
                    v_agent = cls(v_jid, AGENT_PASSWORD, vid)
                    await v_agent.start(auto_register=True)
                    self.agent.vehicle_agents[vid] = v_agent

                    route_len = 0.0
                    try:
                        for e in traci.vehicle.getRoute(vid):
                            if not e.startswith(":"):
                                route_len += traci.edge.getLength(e)
                    except traci.TraCIException:
                        pass
                    self.agent.vehicle_tracker[vid] = {
                        "start": current_time,
                        "type": v_type,
                        "acc_wait": 0.0,
                        "route_len": route_len,
                    }

            # Remover agentes que saíram e registar CSV (uma única vez)
            for vid in traci.simulation.getArrivedIDList():
                if vid in self.agent.vehicle_agents:
                    await self.agent.vehicle_agents.pop(vid).stop()
                vdata = self.agent.vehicle_tracker.pop(vid, None)
                if not vdata:
                    continue
                duration = current_time - float(vdata["start"])
                vtype = vdata["type"]
                route_len_val = float(vdata["route_len"])
                waiting_val = float(vdata["acc_wait"])
                avg_speed_val = (route_len_val / duration) if duration > 0 else 0.0
                if vtype == "emergency":
                    with open(self.agent.emergency_csv, "a", newline="", encoding="utf-8") as f:
                        csv.writer(f).writerow([
                            vid, f"{duration:.2f}", f"{waiting_val:.2f}",
                            f"{route_len_val:.1f}", f"{avg_speed_val:.2f}", self.agent.step_count,
                        ])
                else:
                    with open(self.agent.trips_csv, "a", newline="", encoding="utf-8") as f:
                        csv.writer(f).writerow([
                            vid, vtype, f"{duration:.2f}", f"{waiting_val:.2f}",
                            f"{route_len_val:.1f}", self.agent.step_count,
                        ])

            # Detetar colisões e teleports neste step
            safety_events = self.agent._detect_collisions_and_teleports()
            step_collisions = sum(1 for e in safety_events if e["type"] == "collision")
            step_harsh_brakes = 0

            # Métricas globais + perceções aos VehicleAgents + deteção de travagem brusca
            vehicle_list = traci.vehicle.getIDList()
            n_cars = len(vehicle_list)
            total_speed = total_wait = total_co2 = 0.0
            halting = 0
            veh_snapshot = []
            for vid in vehicle_list:
                try:
                    if vid in self.agent.vehicle_tracker:
                        self.agent.vehicle_tracker[vid]["acc_wait"] = float(
                            traci.vehicle.getAccumulatedWaitingTime(vid)
                        )
                    sp = traci.vehicle.getSpeed(vid)
                    accel = traci.vehicle.getAcceleration(vid)
                    total_speed += sp
                    total_wait += traci.vehicle.getWaitingTime(vid)
                    total_co2 += float(traci.vehicle.getCO2Emission(vid))
                    if sp < 0.1:
                        halting += 1

                    # Detetar travagem brusca
                    if accel <= HARSH_BRAKE_THRESHOLD:
                        step_harsh_brakes += 1
                        vx, vy = traci.vehicle.getPosition(vid)
                        lane_id = traci.vehicle.getLaneID(vid)
                        safety_events.append(self.agent._record_safety_event(
                            "harsh_brake", vid, "", accel, vx, vy, lane_id,
                        ))

                    # Perceção para GLOSA (sem acesso direto ao TraCI no VehicleAgent)
                    if vid in self.agent.vehicle_agents:
                        next_tls = traci.vehicle.getNextTLS(vid)
                        tls_info = None
                        if next_tls:
                            tid, tidx, dist, st = next_tls[0]
                            tls_info = {"tls_id": tid, "dist": round(dist, 2), "state": st}
                        safe_vid = vid.replace(".", "_")
                        pmsg = message.Message(to=f"car_{safe_vid}@{XMPP_DOMAIN}")
                        pmsg.set_metadata("type", "vehicle_perception")
                        pmsg.body = json.dumps({"speed": round(sp, 2), "next_tls": tls_info})
                        await self.send(pmsg)

                    if self.agent.trace_fp:
                        vx, vy = traci.vehicle.getPosition(vid)
                        veh_snapshot.append([
                            vid,
                            1 if traci.vehicle.getTypeID(vid) == "emergency" else 0,
                            round(vx, 2), round(vy, 2),
                            round(traci.vehicle.getAngle(vid), 1),
                            round(sp, 2),
                        ])
                except traci.TraCIException:
                    continue

            if n_cars > 0:
                avg_speed = total_speed / n_cars
                with open(self.agent.global_csv, "a", newline="", encoding="utf-8") as f:
                    csv.writer(f).writerow([
                        self.agent.step_count, n_cars, f"{avg_speed:.2f}",
                        f"{total_wait:.1f}", f"{total_co2:.1f}", halting,
                        step_collisions, step_harsh_brakes,
                    ])

            tls_snapshot = await self.process_sensors_and_broadcast()

            if self.agent.trace_fp:
                self.agent.trace_fp.write(json.dumps({
                    "step": self.agent.step_count,
                    "active": n_cars,
                    "halting": halting,
                    "avg_speed": round(total_speed / n_cars, 2) if n_cars else 0.0,
                    "co2": round(total_co2, 1),
                    "collisions": step_collisions,
                    "harsh_brakes": step_harsh_brakes,
                    "safety_events": safety_events,
                    "tls": tls_snapshot,
                    "veh": veh_snapshot,
                }) + "\n")
                self.agent.trace_fp.flush()

            if self.step >= SIM_MAX_STEPS:
                if self.agent.trace_fp:
                    self.agent.trace_fp.close()
                    self.agent.trace_fp = None
                traci.close()
                self.agent._sumo_started = False
                self.kill()

        async def process_sensors_and_broadcast(self) -> dict:
            is_peak = bool(self.agent.traffic_generator and self.agent.traffic_generator.is_peak)
            tls_snapshot = {}
            for tls_id in self.agent.tls_ids:
                current_light_state = traci.trafficlight.getRedYellowGreenState(tls_id)
                links = traci.trafficlight.getControlledLinks(tls_id)
                controlled_edges = {
                    traci.lane.getEdgeID(lg[0][0]) for lg in links if lg
                }
                tls_snapshot[tls_id] = {"state": current_light_state}

                edge_stats = {}
                for eid in controlled_edges:
                    try:
                        base_tt = traci.edge.getTraveltime(eid)
                    except traci.TraCIException:
                        base_tt = 10.0
                    edge_stats[eid] = {
                        "n": 0, "wt": 0.0, "p": 0.0,
                        "lights": current_light_state,
                        "emergency": False, "emergency_dist": 0.0,
                        "base_tt": round(base_tt, 2),
                        "is_peak": is_peak,
                    }

                seen_lanes = set()
                for lg in links:
                    if not lg:
                        continue
                    lane_id = lg[0][0]
                    if lane_id in seen_lanes:
                        continue
                    seen_lanes.add(lane_id)

                    edge_id = traci.lane.getEdgeID(lane_id)
                    current_vehs = set(traci.lane.getLastStepVehicleIDs(lane_id))

                    prev_vehs = self.agent.last_step_vehicles.get(lane_id, set())
                    cars_left = prev_vehs - current_vehs
                    if cars_left:
                        m = message.Message(to=f"{edge_id}_{tls_id}@{XMPP_DOMAIN}")
                        m.set_metadata("type", "car_passed")
                        m.body = str(len(cars_left))
                        await self.send(m)

                    lane_len = traci.lane.getLength(lane_id)
                    has_emergency = False
                    emergency_dist = 0.0
                    sent_extend = False
                    for vid in current_vehs:
                        try:
                            sp = traci.vehicle.getSpeed(vid)
                            pos = traci.vehicle.getLanePosition(vid)
                            dist = max(0.0, lane_len - pos)
                            stop_dist = (sp ** 2) / (2.0 * max(0.5, COMFORT_DECEL))
                            if not sent_extend and sp > 8.0 and 2.0 < dist < stop_dist:
                                fm = message.Message(to=f"{edge_id}_{tls_id}@{XMPP_DOMAIN}")
                                fm.set_metadata("type", "force_extend")
                                await self.send(fm)
                                sent_extend = True
                            if traci.vehicle.getTypeID(vid) == "emergency":
                                has_emergency = True
                                emergency_dist = max(emergency_dist, max(0.0, 150.0 - dist))
                            if dist < 150.0:
                                edge_stats[edge_id]["p"] += (150.0 - dist) / 150.0
                        except traci.TraCIException:
                            continue

                    edge_stats[edge_id]["n"] += len(current_vehs)
                    edge_stats[edge_id]["wt"] += traci.lane.getWaitingTime(lane_id)
                    if has_emergency:
                        edge_stats[edge_id]["emergency"] = True
                        edge_stats[edge_id]["emergency_dist"] = max(
                            edge_stats[edge_id]["emergency_dist"], emergency_dist
                        )
                    self.agent.last_step_vehicles[lane_id] = current_vehs

                if edge_stats:
                    body = json.dumps(edge_stats)
                    for eid in edge_stats:
                        um = message.Message(to=f"{eid}_{tls_id}@{XMPP_DOMAIN}")
                        um.set_metadata("type", "env_update")
                        um.body = body
                        await self.send(um)
                    dm = message.Message(to=f"disruption@{XMPP_DOMAIN}")
                    dm.set_metadata("type", "env_update")
                    dm.body = body
                    await self.send(dm)

            return tls_snapshot

    class HandleSignalCommandsBehaviour(behaviour.CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=0.05)
            if not msg:
                return
            try:
                data = json.loads(msg.body)
                tls_id = data["tls_id"]
                my_indexes = data["indexes"]
                desired_char = data["state"]
                my_orientation = data.get("orientation", "unknown")

                if my_orientation != "unknown":
                    for idx in my_indexes:
                        self.agent.index_orientations[tls_id][idx] = my_orientation

                current_str = traci.trafficlight.getRedYellowGreenState(tls_id)
                if desired_char == "G":
                    is_safe = True
                    for i, ch in enumerate(current_str):
                        if i not in my_indexes and ch.lower() in ("g", "y"):
                            other_ori = self.agent.index_orientations[tls_id].get(i, "unknown")
                            if other_ori != my_orientation:
                                is_safe = False
                                break
                    if not is_safe:
                        return

                complex_state = data.get("complex_state", {}) or {}
                state_list = list(current_str)
                changed = False
                for idx in my_indexes:
                    if idx < len(state_list):
                        target = complex_state.get(str(idx), complex_state.get(idx, desired_char))
                        if state_list[idx] != target:
                            state_list[idx] = target
                            changed = True
                if changed:
                    traci.trafficlight.setRedYellowGreenState(tls_id, "".join(state_list))
            except Exception as exc:
                print(f"[ENV ERROR] {exc}")

    class QueueCommandsBehaviour(behaviour.CyclicBehaviour):
        def __init__(self, target_list: list[dict], **kwargs):
            super().__init__(**kwargs)
            self._target_list = target_list

        async def run(self):
            msg = await self.receive(timeout=0.05)
            if not msg:
                return
            try:
                self._target_list.append(json.loads(msg.body))
            except json.JSONDecodeError:
                pass

    async def setup(self):
        print(f"EnvironmentAgent {self.jid} ready.")
        self.add_behaviour(self.RunSimulationBehaviour())

        cmd_tpl = Template()
        cmd_tpl.set_metadata("type", "set_light_state")
        self.add_behaviour(self.HandleSignalCommandsBehaviour(), cmd_tpl)

        veh_tpl = Template()
        veh_tpl.set_metadata("type", "vehicle_command")
        self.add_behaviour(self.QueueCommandsBehaviour(self._pending_vehicle_cmds), veh_tpl)

        dis_tpl = Template()
        dis_tpl.set_metadata("type", "disruption_command")
        self.add_behaviour(self.QueueCommandsBehaviour(self._pending_disruption_cmds), dis_tpl)