"""Deterministic synthetic data generator for Vigilance (simulation only).

Generates a fictional Himalayan hill district graph (12 villages, 3 shelters,
16 roads), dispatchable emergency resources (including exactly 1 helicopter with
a short closing weather window), 6 synthetic protocol notes marked as demo content,
and 50 mixed Hindi/English/Hinglish distress messages including a fixed pair
that creates the signature helicopter conflict.
"""

from __future__ import annotations

import argparse
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Tuple

from backend.models import (
    DistressMessage,
    DistrictGraph,
    EmergencyType,
    ProtocolNote,
    Resource,
    ResourceKind,
    Road,
    RoadStatus,
    Severity,
    Shelter,
    ShelterReserve,
    SyntheticDataset,
    Village,
)

DEFAULT_SEED = 42
BASE_STORM_TIMESTAMP = datetime(2026, 12, 18, 21, 0, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
PROTOCOL_DISCLAIMER = "DEMO CONTENT ONLY — NOT MEDICAL OR OPERATIONAL ADVICE."

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = ROOT_DIR / "data"


def build_villages() -> List[Village]:
    """Return 12 fictional mountain villages in Rudragiri Hill District."""
    specs = [
        ("V01", "Kailashpur", 1650, 4200, 320, 460, True, True),
        ("V02", "Deodarwadi", 1950, 1400, 210, 370, False, False),
        ("V03", "Buransghat", 2100, 1150, 430, 360, False, False),
        ("V04", "Thandapani", 2350, 920, 150, 260, False, False),
        ("V05", "Shikhar Ridge", 2850, 480, 260, 170, False, False),
        ("V06", "Nandakot", 2600, 760, 370, 230, False, False),
        ("V07", "Chamba Khal", 2200, 1850, 500, 270, False, True),
        ("V08", "Surya Top", 2950, 310, 220, 70, False, False),
        ("V09", "Pindari Bend", 2450, 640, 460, 160, False, False),
        ("V10", "Gaurikund Base", 2050, 2100, 580, 370, False, True),
        ("V11", "Rishiganga", 2500, 590, 620, 220, False, False),
        ("V12", "Meghdoot Valley", 2700, 410, 560, 80, False, False),
    ]
    return [
        Village(
            id=vid,
            name=name,
            elevation_m=elev,
            population=pop,
            x=x,
            y=y,
            has_helipad=helipad,
            has_shelter=shelter,
        )
        for vid, name, elev, pop, x, y, helipad, shelter in specs
    ]


def build_roads(villages: List[Village]) -> List[Road]:
    """Return 16 roads connecting all 12 villages; key high-altitude routes start blocked."""
    vmap: Dict[str, Village] = {v.id: v for v in villages}
    # (id, from_id, to_id, dist_km, travel_min, status, alt_mode, block_reason)
    edge_specs: List[Tuple[str, str, str, float, int, RoadStatus, str, str | None]] = [
        ("ROAD-01", "V01", "V02", 14.0, 28, RoadStatus.OPEN, "none", None),
        ("ROAD-02", "V01", "V03", 16.5, 32, RoadStatus.OPEN, "none", None),
        ("ROAD-03", "V01", "V10", 24.0, 45, RoadStatus.OPEN, "none", None),
        ("ROAD-04", "V02", "V04", 12.0, 30, RoadStatus.OPEN, "none", None),
        ("ROAD-05", "V02", "V06", 18.0, 42, RoadStatus.OPEN, "snowcat_detour", None),
        ("ROAD-06", "V03", "V06", 13.5, 34, RoadStatus.OPEN, "none", None),
        ("ROAD-07", "V03", "V07", 11.0, 25, RoadStatus.OPEN, "none", None),
        ("ROAD-08", "V04", "V05", 15.0, 40, RoadStatus.BLOCKED, "foot_trail", "heavy_snowfall"),
        ("ROAD-09", "V05", "V06", 11.5, 32, RoadStatus.OPEN, "none", None),
        ("ROAD-10", "V05", "V08", 13.0, 45, RoadStatus.BLOCKED, "none", "avalanche_debris"),
        ("ROAD-11", "V06", "V09", 14.0, 36, RoadStatus.OPEN, "none", None),
        ("ROAD-12", "V07", "V09", 12.5, 30, RoadStatus.OPEN, "none", None),
        ("ROAD-13", "V07", "V10", 13.0, 28, RoadStatus.BLOCKED, "none", "heavy_snowfall"),
        ("ROAD-14", "V10", "V11", 17.0, 44, RoadStatus.BLOCKED, "foot_trail", "heavy_snowfall"),
        ("ROAD-15", "V09", "V11", 15.5, 38, RoadStatus.OPEN, "none", None),
        ("ROAD-16", "V09", "V12", 16.0, 48, RoadStatus.BLOCKED, "none", "heavy_snowfall"),
    ]
    roads: List[Road] = []
    for rid, u, v, dist, tmin, status, alt_mode, reason in edge_specs:
        roads.append(
            Road(
                id=rid,
                from_village_id=u,
                to_village_id=v,
                from_village=vmap[u].name,
                to_village=vmap[v].name,
                distance_km=dist,
                travel_time_min=tmin,
                status=status,
                alt_mode=alt_mode,
                block_reason=reason,
            )
        )
    return roads


def build_shelters(villages: List[Village]) -> List[Shelter]:
    """Return 3 shelters with positive minimum reserves for every supply category."""
    vmap: Dict[str, Village] = {v.id: v for v in villages}
    return [
        Shelter(
            id="SHL-01",
            name="Kailashpur Relief Shelter",
            village_id="V01",
            village=vmap["V01"].name,
            beds_total=120,
            beds_free=68,
            fuel_liters=900,
            food_rations=450,
            medical_kits=65,
            minimum_reserve=ShelterReserve(
                beds=15,
                fuel_liters=200,
                food_rations=100,
                medical_kits=15,
            ),
            status="operational",
        ),
        Shelter(
            id="SHL-02",
            name="Gaurikund Community Shelter",
            village_id="V10",
            village=vmap["V10"].name,
            beds_total=80,
            beds_free=18,
            fuel_liters=165,
            food_rations=92,
            medical_kits=14,
            minimum_reserve=ShelterReserve(
                beds=10,
                fuel_liters=150,
                food_rations=80,
                medical_kits=10,
            ),
            status="low_supply_warning",
        ),
        Shelter(
            id="SHL-03",
            name="Chamba Khal Heated Refuge",
            village_id="V07",
            village=vmap["V07"].name,
            beds_total=60,
            beds_free=24,
            fuel_liters=420,
            food_rations=210,
            medical_kits=28,
            minimum_reserve=ShelterReserve(
                beds=8,
                fuel_liters=120,
                food_rations=60,
                medical_kits=8,
            ),
            status="operational",
        ),
    ]


def build_resources(villages: List[Village]) -> List[Resource]:
    """Return scarce dispatchable assets, including exactly one helicopter."""
    vmap: Dict[str, Village] = {v.id: v for v in villages}
    specs = [
        (
            "RES-HEL-01",
            "Garuda-1 Rescue Helicopter",
            ResourceKind.HELICOPTER,
            "V01",
            4,
            35,   # short closing weather window in minutes
            140,
            True,
        ),
        ("RES-SNOW-01", "Snow-Clearing Team Alpha", ResourceKind.SNOW_CLEARING_TEAM, "V01", 1, None, None, False),
        ("RES-SNOW-02", "Snow-Clearing Team Bravo", ResourceKind.SNOW_CLEARING_TEAM, "V07", 1, None, None, False),
        ("RES-AVA-01", "Avalanche Rescue Team 1", ResourceKind.AVALANCHE_RESCUE_TEAM, "V01", 6, None, None, False),
        ("RES-AVA-02", "Avalanche Rescue Team 2", ResourceKind.AVALANCHE_RESCUE_TEAM, "V03", 6, None, None, False),
        ("RES-AMB-01", "Mountain Ambulance 01", ResourceKind.AMBULANCE, "V01", 2, None, None, False),
        ("RES-AMB-02", "Mountain Ambulance 02", ResourceKind.AMBULANCE, "V07", 2, None, None, False),
        ("RES-AMB-03", "Mountain Ambulance 03", ResourceKind.AMBULANCE, "V10", 2, None, None, False),
        ("RES-MED-01", "Rapid Medical Team 1", ResourceKind.MEDICAL_TEAM, "V01", 4, None, None, False),
        ("RES-MED-02", "Rapid Medical Team 2", ResourceKind.MEDICAL_TEAM, "V10", 4, None, None, False),
        ("RES-GEN-01", "Mobile Diesel Generator 15kVA", ResourceKind.GENERATOR, "V01", 1, None, None, False),
        ("RES-GEN-02", "Mobile Diesel Generator 10kVA", ResourceKind.GENERATOR, "V07", 1, None, None, False),
        ("RES-CONV-01", "Winter Supply Convoy 1", ResourceKind.SUPPLY_CONVOY, "V01", 1, None, None, False),
        ("RES-CONV-02", "Winter Supply Convoy 2", ResourceKind.SUPPLY_CONVOY, "V03", 1, None, None, False),
        ("RES-VEH-01", "4x4 Tracked Rescue Vehicle 1", ResourceKind.RESCUE_VEHICLE, "V01", 6, None, None, False),
        ("RES-VEH-02", "4x4 Tracked Rescue Vehicle 2", ResourceKind.RESCUE_VEHICLE, "V07", 6, None, None, False),
    ]
    return [
        Resource(
            id=rid,
            name=name,
            kind=kind,
            location=vmap[vid].name,
            village_id=vid,
            status="available",
            capacity=cap,
            weather_window_min=win,
            cruise_speed_kmh=speed,
            requires_supervisor_approval=sup,
        )
        for rid, name, kind, vid, cap, win, speed, sup in specs
    ]


def build_protocols() -> List[ProtocolNote]:
    """Return 6 short synthetic protocol notes marked as demo content only."""
    notes = [
        (
            "PROTO-01",
            "avalanche_burial_window",
            "Avalanche Burial Survival Window",
            "[DEMO ONLY - NOT MEDICAL ADVICE] In simulated avalanche entrapments, survival drops rapidly after 30 minutes of burial. Prioritize immediate avalanche team or helicopter extraction for confirmed trapped groups.",
        ),
        (
            "PROTO-02",
            "hypothermia_triage",
            "Hypothermia and Frostbite Staging",
            "[DEMO ONLY - NOT MEDICAL ADVICE] Severe hypothermia with altered consciousness or immobility is CRITICAL. Provide passive/active external warming and evacuate immediately; keep last ambulance reserved for critical cases.",
        ),
        (
            "PROTO-03",
            "helicopter_weather_limits",
            "Single Helicopter Weather-Window Rule",
            "[DEMO ONLY - NOT MEDICAL ADVICE] Only one helicopter exists for the district. Dispatch strictly to CRITICAL cases whose flight time fits the remaining weather window, and require explicit supervisor approval.",
        ),
        (
            "PROTO-04",
            "road_clearance_cascade",
            "Road Clearance Before Ground Dispatch",
            "[DEMO ONLY - NOT MEDICAL ADVICE] Do not dispatch ambulances, rescue vehicles, or supply convoys along a blocked road without a viable alternative mode. Assign a snow-clearing team first to reopen the corridor.",
        ),
        (
            "PROTO-05",
            "shelter_minimum_reserve",
            "Shelter Minimum Reserve Protection",
            "[DEMO ONLY - NOT MEDICAL ADVICE] Shelters must maintain positive minimum reserves of beds, heating fuel, food rations, and medical kits. Trigger a supply convoy when stock nears the reserve threshold.",
        ),
        (
            "PROTO-06",
            "power_outage_vulnerability",
            "Remote Settlement Power Outage Priority",
            "[DEMO ONLY - NOT MEDICAL ADVICE] Extended winter power cuts in high-elevation villages rapidly escalate hypothermia risk for elders and infants. Prioritize mobile generators for cut-off settlements with vulnerable residents.",
        ),
    ]
    return [
        ProtocolNote(
            id=pid,
            topic=topic,
            title=title,
            text=text,
            disclaimer=PROTOCOL_DISCLAIMER,
        )
        for pid, topic, title, text in notes
    ]


def build_messages(villages: List[Village], seed: int = DEFAULT_SEED) -> List[DistressMessage]:
    """Return 50 deterministic mixed-language distress messages with the fixed helicopter conflict."""
    rng = random.Random(seed)
    v_by_name: Dict[str, Village] = {v.name: v for v in villages}

    # Fixed conflict pair (always present; MSG-001 & MSG-002 compete for RES-HEL-01 inside 35-min window)
    conflict_pair = [
        {
            "id": "MSG-001",
            "language": "en",
            "channel": "radio_transcript",
            "village": "Surya Top",
            "text": "URGENT SOS from Surya Top ridge! Avalanche hit the viewpoint road 10 minutes ago, 6 tourists trapped under snow and road is completely buried. Immediate helicopter rescue needed!",
            "expected_emergency_type": EmergencyType.AVALANCHE,
            "expected_severity": Severity.CRITICAL,
            "people_affected_hint": 6,
            "estimated_flight_time_min": 20,
            "requires_helicopter_conflict": True,
            "conflict_group": "HELI_CONFLICT_01",
            "is_vague": False,
            "duplicate_of": None,
        },
        {
            "id": "MSG-002",
            "language": "hinglish",
            "channel": "whatsapp_sim",
            "village": "Meghdoot Valley",
            "text": "Emergency Meghdoot Valley!! Dada ji unconscious hain severe hypothermia aur frostbite se, saans kam chal rahi hai. Road poori tarah band hai, bina helicopter evacuation nahi ho payega!",
            "expected_emergency_type": EmergencyType.HYPOTHERMIA_FROSTBITE,
            "expected_severity": Severity.CRITICAL,
            "people_affected_hint": 1,
            "estimated_flight_time_min": 22,
            "requires_helicopter_conflict": True,
            "conflict_group": "HELI_CONFLICT_01",
            "is_vague": False,
            "duplicate_of": None,
        },
    ]

    # 48 additional deterministic surge messages covering all 6 emergency types,
    # mixed English / Hindi / Hinglish, plus vague and duplicate reports.
    surge_pool = [
        # Heavy snowfall road blocks (8)
        ("en", "radio_transcript", "Shikhar Ridge", "Heavy snowfall has completely blocked the road between Thandapani and Shikhar Ridge. Two-foot drifts, no vehicles can pass.", EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK, Severity.HIGH, 0, False, None),
        ("hinglish", "whatsapp_sim", "Chamba Khal", "Chamba Khal se Gaurikund Base wala highway baraf se jam ho gaya hai, snow-clearing team jaldi bhejo.", EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK, Severity.HIGH, 0, False, None),
        ("hi", "sms", "Rishiganga", "Rishiganga जाने वाली सड़क पर भारी बर्फबारी से रास्ता बंद हो गया है, कृपया JCB या स्नो टीम भेजें।", EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK, Severity.HIGH, 0, False, None),
        ("en", "sms", "Thandapani", "Landslide and snowbank blocking Thandapani upper bend. Ambulances cannot climb without clearing.", EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK, Severity.HIGH, 0, False, None),
        ("hinglish", "whatsapp_sim", "Meghdoot Valley", "Meghdoot Valley ka road 4 feet baraf ke neeche dab gaya hai, koi gaadi nahi nikal sakti.", EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK, Severity.CRITICAL, 0, False, None),
        ("hi", "voice_call_transcript", "Buransghat", "Buransghat बाजार के आगे मुख्य मार्ग पर बर्फ जम गई है, गाड़ियां फिसल रही हैं।", EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK, Severity.MEDIUM, 0, False, None),
        ("en", "sms", "Nandakot", "Snowfall intensifying near Nandakot pass, visibility near zero and trees down across lane.", EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK, Severity.MEDIUM, 0, False, None),
        ("hinglish", "whatsapp_sim", "Deodarwadi", "Deodarwadi checkpost ke paas snowdrift aa gaya hai, ek lane band hai.", EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK, Severity.LOW, 0, False, None),

        # Avalanches (6)
        ("hi", "radio_transcript", "Surya Top", "Surya Top में फिर से हिमस्खलन हुआ है! 6 सैलानी फंसे हैं और रास्ता पूरी तरह बंद है, मदद भेजें!", EmergencyType.AVALANCHE, Severity.CRITICAL, 6, False, "MSG-001"),
        ("hinglish", "whatsapp_sim", "Shikhar Ridge", "Shikhar Ridge ke north slope pe chhota avalanche aaya hai, 3 local shepherds cabin ke andar phanse hain.", EmergencyType.AVALANCHE, Severity.CRITICAL, 3, False, None),
        ("en", "radio_transcript", "Pindari Bend", "Avalanche debris swept across Pindari Bend bridge! One tractor driver missing near the ridge.", EmergencyType.AVALANCHE, Severity.CRITICAL, 1, False, None),
        ("hi", "sms", "Nandakot", "Nandakot ऊपरी ढलान पर बर्फ खिसकी है, दो झोपड़ियों के बाहर रास्ता बंद हो गया है।", EmergencyType.AVALANCHE, Severity.HIGH, 4, False, None),
        ("en", "voice_call_transcript", "Surya Top", "Second call from Surya Top tea stall: people are shouting from near the buried parking lot!", EmergencyType.AVALANCHE, Severity.CRITICAL, 6, False, "MSG-001"),
        ("hinglish", "sms", "Pindari Bend", "Pindari Bend bridge pe baraf ka pahad gir gaya hai, ek aadmi fasa lag raha hai.", EmergencyType.AVALANCHE, Severity.CRITICAL, 1, False, None),

        # Stranded travellers (9)
        ("hinglish", "whatsapp_sim", "Shikhar Ridge", "Hum log 9 travellers Shikhar Ridge ke paas ek tourist tempo mein phanse hain, diesel khatam hone wala hai.", EmergencyType.STRANDED_TRAVELLERS, Severity.HIGH, 9, False, None),
        ("en", "sms", "Thandapani", "Family of 4 including two children stranded in Maruti Swift near Thandapani milestone 8. Freezing cold.", EmergencyType.STRANDED_TRAVELLERS, Severity.HIGH, 4, False, None),
        ("hi", "voice_call_transcript", "Buransghat", "Buransghat मोड़ पर एक बस फंस गई है, करीब 14 यात्री ठंड में बैठे हैं।", EmergencyType.STRANDED_TRAVELLERS, Severity.HIGH, 14, False, None),
        ("hinglish", "whatsapp_sim", "Nandakot", "Nandakot bypass pe 5 bikers phanse hain, raat ho gayi aur baraf badh rahi hai.", EmergencyType.STRANDED_TRAVELLERS, Severity.MEDIUM, 5, False, None),
        ("en", "radio_transcript", "Pindari Bend", "Two survey engineers stranded at Pindari Bend relay hut, batteries at 10 percent.", EmergencyType.STRANDED_TRAVELLERS, Severity.MEDIUM, 2, False, None),
        ("hi", "sms", "Deodarwadi", "Deodarwadi पुल के पास 3 गाड़ियां फंस गई हैं, लोग शेल्टर जाना चाहते हैं।", EmergencyType.STRANDED_TRAVELLERS, Severity.MEDIUM, 7, False, None),
        ("hinglish", "sms", "Thandapani", "Bhai Thandapani ke paas humari Swift baraf mein phansi hai, 4 log hain bachao!", EmergencyType.STRANDED_TRAVELLERS, Severity.HIGH, 4, False, None),
        ("en", "whatsapp_sim", "Gaurikund Base", "Six pilgrims stranded at Gaurikund Base parking lot requesting warm shelter beds.", EmergencyType.STRANDED_TRAVELLERS, Severity.MEDIUM, 6, False, None),
        ("hi", "whatsapp_sim", "Chamba Khal", "Chamba Khal बाजार में 5 मजदूर फंसे हैं, घर नहीं जा पा रहे, आश्रय चाहिए।", EmergencyType.STRANDED_TRAVELLERS, Severity.LOW, 5, False, None),

        # Hypothermia & frostbite (9)
        ("en", "voice_call_transcript", "Meghdoot Valley", "Please help Meghdoot Valley! Our grandfather is unresponsive and ice cold, road is shut.", EmergencyType.HYPOTHERMIA_FROSTBITE, Severity.CRITICAL, 1, False, "MSG-002"),
        ("hi", "whatsapp_sim", "Rishiganga", "Rishiganga गांव में दो बच्चों के हाथ-पैर सुन्न पड़ गए हैं, तेज कंपकंपी और फ्रॉस्टबाइट के लक्षण हैं।", EmergencyType.HYPOTHERMIA_FROSTBITE, Severity.CRITICAL, 2, False, None),
        ("hinglish", "voice_call_transcript", "Shikhar Ridge", "Shikhar Ridge cabin mein ek buzurg ko severe hypothermia ho raha hai, body bilkul thandi pad gayi hai.", EmergencyType.HYPOTHERMIA_FROSTBITE, Severity.CRITICAL, 1, False, None),
        ("en", "sms", "Nandakot", "Trekker at Nandakot homestay has blackened toes from frostbite and slurred speech. Needs medical team.", EmergencyType.HYPOTHERMIA_FROSTBITE, Severity.HIGH, 1, False, None),
        ("hi", "sms", "Thandapani", "Thandapani में एक बुजुर्ग महिला को ठंड से बहुत तेज बुखार और सुस्ती है, एंबुलेंस चाहिए।", EmergencyType.HYPOTHERMIA_FROSTBITE, Severity.HIGH, 1, False, None),
        ("hinglish", "whatsapp_sim", "Buransghat", "Buransghat mein ek tourist ko halka cold aur ankle sprain hai, ambulance bhej sakte ho kya?", EmergencyType.HYPOTHERMIA_FROSTBITE, Severity.LOW, 1, False, None),
        ("en", "sms", "Deodarwadi", "Minor frostnip reported on fingers of a shopkeeper in Deodarwadi, conscious and walking, asking for ambulance.", EmergencyType.HYPOTHERMIA_FROSTBITE, Severity.LOW, 1, False, None),
        ("hi", "voice_call_transcript", "Pindari Bend", "Pindari Bend चौकी पर एक व्यक्ति बेहोश जैसा है, शरीर ठंडा है और बोल नहीं पा रहा।", EmergencyType.HYPOTHERMIA_FROSTBITE, Severity.CRITICAL, 1, False, None),
        ("hinglish", "sms", "Kailashpur", "Kailashpur outer ward mein ek homeless aadmi ko hypothermia lag raha hai, shelter shift karna hai.", EmergencyType.HYPOTHERMIA_FROSTBITE, Severity.HIGH, 1, False, None),

        # Power outages (6)
        ("hi", "sms", "Rishiganga", "Rishiganga में शाम 6 बजे से बिजली पूरी तरह गुल है, हीटर बंद हैं और तापमान -8 डिग्री है।", EmergencyType.POWER_OUTAGE, Severity.HIGH, 590, False, None),
        ("hinglish", "whatsapp_sim", "Nandakot", "Nandakot primary health centre ki light gayi hai aur backup battery dead hai, generator bhejo please!", EmergencyType.POWER_OUTAGE, Severity.CRITICAL, 45, False, None),
        ("en", "radio_transcript", "Meghdoot Valley", "Power grid line snapped in Meghdoot Valley. Whole settlement in darkness and heating off.", EmergencyType.POWER_OUTAGE, Severity.HIGH, 410, False, None),
        ("hinglish", "sms", "Pindari Bend", "Pindari Bend mein transformer blast ho gaya baraf se, bijli nahi hai 4 ghante se.", EmergencyType.POWER_OUTAGE, Severity.MEDIUM, 120, False, None),
        ("hi", "whatsapp_sim", "Rishiganga", "Rishiganga गांव में अभी भी बिजली नहीं आई, बुजुर्ग ठंड से परेशान हैं, जनरेटर भेजें।", EmergencyType.POWER_OUTAGE, Severity.HIGH, 590, False, None),
        ("en", "sms", "Buransghat", "Partial power outage on Buransghat east feeder, street lights and water pump down.", EmergencyType.POWER_OUTAGE, Severity.MEDIUM, 80, False, None),

        # Shelter supply shortages (5)
        ("en", "radio_transcript", "Gaurikund Base", "Gaurikund Base shelter manager reporting: diesel heating fuel down to 165 liters and food rations nearly at reserve floor!", EmergencyType.SHELTER_SUPPLY_SHORTAGE, Severity.CRITICAL, 62, False, None),
        ("hinglish", "whatsapp_sim", "Gaurikund Base", "Gaurikund Base shelter mein naye log aa rahe hain par khana aur heating fuel khatam hone wala hai.", EmergencyType.SHELTER_SUPPLY_SHORTAGE, Severity.HIGH, 62, False, None),
        ("hi", "sms", "Chamba Khal", "Chamba Khal आश्रय केंद्र में कंबल और मेडिकल किट कम पड़ रहे हैं, अतिरिक्त सप्लाई भेजें।", EmergencyType.SHELTER_SUPPLY_SHORTAGE, Severity.MEDIUM, 36, False, None),
        ("en", "sms", "Kailashpur", "Kailashpur Relief Shelter expecting overflow from lower valley; request extra baby formula and dry rations.", EmergencyType.SHELTER_SUPPLY_SHORTAGE, Severity.LOW, 52, False, None),
        ("hinglish", "radio_transcript", "Gaurikund Base", "Gaurikund Base shelter warning: agar Chamba Khal road nahi khula toh raat tak fuel reserve toot jayega.", EmergencyType.SHELTER_SUPPLY_SHORTAGE, Severity.CRITICAL, 62, False, None),

        # Vague / incomplete panicked messages (5) - every one still names a real village
        ("hinglish", "sms", "Thandapani", "Help!! Thandapani side mein kuch gadbad ho gayi hai bahut baraf hai jaldi aao!", EmergencyType.STRANDED_TRAVELLERS, Severity.MEDIUM, None, True, None),
        ("hi", "voice_call_transcript", "Nandakot", "Nandakot के पास... आवाज कट रही है... कुछ लोग फंस गए हैं शायद... जल्दी...", EmergencyType.STRANDED_TRAVELLERS, Severity.HIGH, None, True, None),
        ("en", "sms", "Rishiganga", "SOS Rishiganga no power freezing please send someone fast", EmergencyType.POWER_OUTAGE, Severity.HIGH, None, True, None),
        ("hinglish", "whatsapp_sim", "Deodarwadi", "Deodarwadi mein haalat kharab hai koi team free hai toh bhej do please.", EmergencyType.HEAVY_SNOWFALL_ROAD_BLOCK, Severity.LOW, None, True, None),
        ("hi", "sms", "Pindari Bend", "Pindari Bend ऊपर कुछ गिरा है जोर से आवाज आई है नेटवर्क जा रहा है।", EmergencyType.AVALANCHE, Severity.HIGH, None, True, None),
    ]

    assert len(conflict_pair) + len(surge_pool) == 50

    # Shuffle only the 48 surge messages deterministically; keep conflict pair at the front
    # so the demo surge reliably surfaces the conflict immediately.
    shuffled_pool = list(surge_pool)
    rng.shuffle(shuffled_pool)

    # Resolve duplicate references cleanly after shuffling
    messages: List[DistressMessage] = []
    for idx, item in enumerate(conflict_pair):
        ts = (BASE_STORM_TIMESTAMP + timedelta(seconds=idx * 15)).isoformat()
        v = v_by_name[item["village"]]
        messages.append(
            DistressMessage(
                id=item["id"],
                received_at=ts,
                language=item["language"],
                channel=item["channel"],
                village_id=v.id,
                village=v.name,
                text=item["text"],
                expected_emergency_type=item["expected_emergency_type"],
                expected_severity=item["expected_severity"],
                people_affected_hint=item["people_affected_hint"],
                estimated_flight_time_min=item["estimated_flight_time_min"],
                requires_helicopter_conflict=item["requires_helicopter_conflict"],
                conflict_group=item["conflict_group"],
                is_vague=item["is_vague"],
                duplicate_of=item["duplicate_of"],
            )
        )

    for offset, row in enumerate(shuffled_pool, start=3):
        lang, channel, vname, text, etype, sev, people, is_vague, dup_of = row
        v = v_by_name[vname]
        # Deterministic spacing of 8 to 22 seconds across the surge window
        delta_sec = 30 + (offset - 3) * 14 + rng.randint(0, 5)
        ts = (BASE_STORM_TIMESTAMP + timedelta(seconds=delta_sec)).isoformat()
        messages.append(
            DistressMessage(
                id=f"MSG-{offset:03d}",
                received_at=ts,
                language=lang,
                channel=channel,
                village_id=v.id,
                village=v.name,
                text=text,
                expected_emergency_type=etype,
                expected_severity=sev,
                people_affected_hint=people,
                estimated_flight_time_min=None,
                requires_helicopter_conflict=False,
                conflict_group=None,
                is_vague=is_vague,
                duplicate_of=dup_of,
            )
        )

    return messages


def generate_dataset(seed: int = DEFAULT_SEED) -> SyntheticDataset:
    """Generate the complete deterministic synthetic dataset."""
    villages = build_villages()
    roads = build_roads(villages)
    shelters = build_shelters(villages)
    resources = build_resources(villages)
    protocols = build_protocols()
    messages = build_messages(villages, seed=seed)

    graph = DistrictGraph(
        district_name="Rudragiri Hill District (Simulation)",
        seed=seed,
        villages=villages,
        roads=roads,
    )
    return SyntheticDataset(
        seed=seed,
        generated_at=BASE_STORM_TIMESTAMP.isoformat(),
        district_graph=graph,
        resources=resources,
        shelters=shelters,
        protocols=protocols,
        messages=messages,
    )


def write_dataset_files(dataset: SyntheticDataset, data_dir: Path = DEFAULT_DATA_DIR) -> Dict[str, Path]:
    """Write deterministic JSON seed files into `data_dir`."""
    data_dir.mkdir(parents=True, exist_ok=True)
    outputs: Dict[str, object] = {
        "district_graph.json": dataset.district_graph.model_dump(by_alias=True),
        "roads.json": [r.model_dump(by_alias=True) for r in dataset.district_graph.roads],
        "resources.json": [r.model_dump() for r in dataset.resources],
        "shelters.json": [s.model_dump() for s in dataset.shelters],
        "protocols.json": [p.model_dump() for p in dataset.protocols],
        "messages.json": [m.model_dump() for m in dataset.messages],
    }
    written: Dict[str, Path] = {}
    for filename, payload in outputs.items():
        path = data_dir / filename
        path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        written[filename] = path
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate deterministic synthetic data for Vigilance.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED, help="Fixed random seed (default: 42).")
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DATA_DIR, help="Directory to write seed JSON files.")
    args = parser.parse_args()

    dataset = generate_dataset(seed=args.seed)
    written = write_dataset_files(dataset, data_dir=args.data_dir)
    print(f"Generated Vigilance synthetic dataset (seed={args.seed}) in {args.data_dir}:")
    print(f"  Villages:  {len(dataset.district_graph.villages)}")
    print(f"  Roads:     {len(dataset.district_graph.roads)}")
    print(f"  Shelters:  {len(dataset.shelters)}")
    print(f"  Resources: {len(dataset.resources)}")
    print(f"  Protocols: {len(dataset.protocols)}")
    print(f"  Messages:  {len(dataset.messages)}")
    for fname, fpath in written.items():
        print(f"  Wrote {fname} -> {fpath}")


if __name__ == "__main__":
    main()
