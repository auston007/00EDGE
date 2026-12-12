"""Fake game data that cycles through every position, for trying the screen without the game."""
import time

PHASES = [("ON_FOOT", None, ""), ("SEATED", "PILOT", "RSI_Perseus_Pilot_Seat_1"),
          ("SEATED", "GUNNER", "RSI_Perseus_Turret_Seat_2"), ("SEATED", "CREW", "RSI_Perseus_Support_Seat_3")]


def run(state, lock):
    state["server"] = {"region": "US East", "shard": "pub_use1b_00000000_000", "ip": "192.0.2.7", "port": "64000",
                       "build": "demo", "joined": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 4320))}
    t0 = time.time()
    while True:
        t = time.time() - t0
        loco, role, seat = PHASES[int(t // 8) % 4]
        actor_state = {"locomotion": "ACTOR_LOCOMOTION_STATE_" + loco, "seat_name": seat, "uec_balance": "1234567"}
        if role:
            actor_state["crew_role"] = "ACTOR_CREW_ROLE_" + role
        frame = {"actor": {"vitals": {"health": {"current": 88, "max": 100}, "hunger": {"current": 64, "max": 100},
                                      "thirst": {"current": 22, "max": 100}, "oxygen": {"current": 1, "max": 1},
                                      "heart_rate": 72}, "state": actor_state}}
        if role:
            frame["vehicle"] = {"state": {"class_name": "RSI_Perseus", "lights_enabled": True,
                                          "power": {"powerplants": True, "engines": True, "shield_generators": True}, "flight": {
                "state": {"is_landed": False, "gear": "VEHICLE_COMPONENT_DEPLOYMENT_STATE_DEPLOYED"},
                "settings": {"ifcs_coupled": {"enabled": True, "active": True}},
                "instruments": {"speed": 214.0, "hydrogen_fuel": 0.71, "quantum_fuel": 0.4}}}}
        if role:
            frame["weapons"] = {"countermeasures": [{"type": "COUNTERMEASURE_TYPE_DECOY", "amount": 12}, {"type": "COUNTERMEASURE_TYPE_NOISE", "amount": 0}]}
        with lock:
            state.update(frame=frame, frame_at=time.time(), link="demo data")
        time.sleep(0.2)
