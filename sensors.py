"""Signal catalog for the user's 2018 SQ5 Car Scanner profile.
Known sensor IDs are profile-specific, never generic UDS DIDs.
No inferred values are added to a vehicle log.
"""
from __future__ import annotations
import math
import re
import unicodedata

# Car Scanner's exported profile IDs confirmed by the user's configured dashboard.
ID_MAP = {
    100001: ('boost_gauge','Gauge boost','psi'), 12: ('rpm','Engine RPM','rpm'),
    13: ('speed','Vehicle speed',''), 14280015: ('engine_torque','Engine torque',''),
    162: ('rail_actual','Fuel rail pressure actual',''), 100002: ('lambda_actual','Lambda actual','lambda'),
    14280054: ('oil_temp','Engine oil temperature',''), 5: ('coolant_temp','Coolant temperature',''),
    100004: ('rail_target','Fuel rail pressure target','psi'), 14280055: ('lpfp_actual','Low-side fuel pressure actual',''),
    14280057: ('lpfp_target','Low-side fuel pressure target',''), 14280060: ('rail_target_native','Fuel rail pressure target (native)',''), 14280059: ('rail_ecu_error','ECU rail error',''),
    806: ('fuel_level','Fuel level',''), 14280064: ('boost_abs_actual','Charge air pressure actual (absolute)',''),
    14280065: ('boost_abs_target','Charge air pressure requested (absolute)',''),
    67: ('barometric','Barometric pressure',''), 17: ('throttle','Absolute throttle position',''),
    97: ('pedal','Accelerator pedal position',''), 137: ('iat','Intake air temperature',''),
    14280028: ('knock_1','Cylinder 1 timing retard',''), 14280029: ('knock_2','Cylinder 2 timing retard',''),
    14280030: ('knock_3','Cylinder 3 timing retard',''), 14280031: ('knock_4','Cylinder 4 timing retard',''),
    14280001: ('knock_5','Cylinder 5 timing retard',''), 14280002: ('knock_6','Cylinder 6 timing retard',''),
    14: ('ignition_timing','Ignition timing advance',''), 100003: ('lambda_target','Lambda target','lambda'),
    6: ('stft','Short-term fuel trim',''), 7: ('ltft','Long-term fuel trim',''), 4: ('load','Engine load',''),
    192: ('charge_air_temp','Charge air cooler temperature',''), 14280086: ('oil_sump_temp','Oil sump temperature',''),
    94: ('ambient_temp','Ambient air temperature',''), 84: ('catalyst_temp','Catalyst temperature',''),
    14280214: ('transmission_temp','Transmission oil temperature',''), 14280233: ('gear','Selected gear',''),
    14280254: ('target_gear','Target gear',''), 14280096: ('atf_temp','TCM ATF temperature',''),
    14280212: ('input_rpm','Transmission input shaft RPM',''), 14280213: ('output_rpm','Transmission output shaft RPM',''),
    14280294: ('gearbox_torque_req','Gearbox torque requested',''), 14280295: ('gearbox_torque_req2','Gearbox torque requested 2',''),
    14280042: ('misfire_rate_1','Cylinder 1 misfires per 1,000 revolutions',''),
    14280043: ('misfire_rate_2','Cylinder 2 misfires per 1,000 revolutions',''),
    14280044: ('misfire_rate_3','Cylinder 3 misfires per 1,000 revolutions',''),
    14280045: ('misfire_rate_4','Cylinder 4 misfires per 1,000 revolutions',''),
    14280004: ('misfire_rate_5','Cylinder 5 misfires per 1,000 revolutions',''),
    14280005: ('misfire_rate_6','Cylinder 6 misfires per 1,000 revolutions',''),
    14280041: ('misfire_total','Total misfires',''), 93: ('relative_throttle','Relative throttle position',''),
    100: ('throttle_command','Throttle actuator command',''), 14280051: ('airflow_target','Airflow target',''),
    14280024: ('torque_limit','Torque limit',''), 14280021: ('ecu_voltage','ECU voltage',''),
    14280130: ('gateway_voltage','Gateway voltage',''), 14280131: ('battery_current','Battery current',''),
    14280135: ('battery_condition','Battery condition',''),
}
META = {key:(label,unit) for key,label,unit in ID_MAP.values()}
META.update({
    'map_abs':('Intake manifold pressure (absolute)',''), 'ethanol':('Ethanol content','%'),
    'absolute_load':('Absolute load','%'), 'fuel_rate':('Engine fuel rate',''),
})
def norm_name(text):
    return re.sub(r'[^a-z0-9]+',' ',unicodedata.normalize('NFKD',str(text)).lower()).strip()

EXACT = {
    'sq5 gauge boost':'boost_gauge','gauge boost':'boost_gauge','boost psi':'boost_gauge',
    'sq5 lambda actual':'lambda_actual','lambda actual':'lambda_actual',
    'sq5 lambda target':'lambda_target','lambda target':'lambda_target',
    'sq5 rail target psi':'rail_target','rail target psi':'rail_target','rail actual psi':'rail_actual',
    'engine rpm':'rpm','rpm':'rpm','engine speed':'rpm','road speed':'speed','vehicle speed':'speed',
    'engine oil':'oil_temp','coolant':'coolant_temp','coolant temperature':'coolant_temp',
    'intake air':'iat','intake air temperature':'iat','charge air cooler':'charge_air_temp',
    'oil sump':'oil_sump_temp','ambient':'ambient_temp','ambient air temperature':'ambient_temp',
    'catalyst':'catalyst_temp','barometric':'barometric',
    'boost actual abs':'boost_abs_actual','boost target abs':'boost_abs_target',
    'boost pressure sensor a':'boost_abs_actual','boost pressure actual':'boost_abs_actual',
    'boost pressure actual value':'boost_abs_actual',
    'rail actual':'rail_actual','rail target':'rail_target','fuel rail pressure a':'rail_actual','fuel rail pressure actual':'rail_actual',
    'lpfp actual':'lpfp_actual','lpfp target':'lpfp_target','fuel level':'fuel_level',
    'st fuel trim':'stft','lt fuel trim':'ltft','calculated load value':'load','engine load':'load',
    'absolute load value':'absolute_load','fuel air commanded equivalence ratio':'lambda_target',
    'ignition advance':'ignition_timing','ignition timing advance':'ignition_timing',
    'transmission oil':'transmission_temp','tcm atf':'atf_temp','selected gear':'gear','target gear':'target_gear',
    'input shaft rpm':'input_rpm','output shaft rpm':'output_rpm','total misfires':'misfire_total',
    'throttle actual':'throttle','absolute throttle position':'throttle','pedal position':'pedal',
    'relative throttle':'relative_throttle','actuator command':'throttle_command','ecu voltage':'ecu_voltage',
    'gateway voltage':'gateway_voltage','battery current':'battery_current','battery condition':'battery_condition',
    'control module voltage':'ecu_voltage','barometric pressure':'barometric',
    'fuel rate':'fuel_rate','engine fuel rate sae':'fuel_rate',
}
EXACT.update({norm_name(label):key for key,(label,unit) in META.items() if norm_name(label)})
for n in range(1,7):
    EXACT['cyl %d retard'%n] = 'knock_%d'%n
    EXACT['cyl %d 1k rev'%n] = 'misfire_rate_%d'%n
PRESSURE_KEYS = {'boost_gauge','boost_abs_actual','boost_abs_target','map_abs','barometric','rail_actual','rail_target','rail_target_native','lpfp_actual','lpfp_target','rail_ecu_error'}
TEMP_KEYS = {'coolant_temp','oil_temp','oil_sump_temp','transmission_temp','atf_temp','iat','charge_air_temp','ambient_temp','catalyst_temp'}

def label_key(label, sensor_id=None):
    n = norm_name(label)
    # Avoid storing location coordinates from a private archive in the queryable database.
    if re.search(r'\b(?:gps\s+)?(?:latitude|longitude)\b', n) or n in ('vin','vehicle identification number'):
        return None
    if isinstance(sensor_id,str):
        try: sensor_id = int(sensor_id.strip())
        except ValueError: sensor_id=None
    if sensor_id in ID_MAP:
        return ID_MAP[sensor_id][0]
    if n in EXACT: return EXACT[n]
    # Text labels from exported localized English app forms.
    if re.search(r'\b(?:retard|knock)\b', n):
        m = re.search(r'(?:cyl(?:inder)?\s*)[\- ]?(\d)', n)
        if m and 1<=int(m.group(1))<=6 and ('retard' in n or 'correction' in n):
            return 'knock_'+m.group(1)
    if 'misfire' in n:
        m = re.search(r'(?:cyl(?:inder)?\s*)[\- ]?(\d)',n)
        if m and 1<=int(m.group(1))<=6:
            return ('misfire_rate_' if ('1000' in n or '1k' in n or 'per' in n) else 'misfire_count_')+m.group(1)
        if 'total' in n: return 'misfire_total'
    target=any(w in n for w in ('target','specified','request','commanded','desired','setpoint'))
    actual=any(w in n for w in ('actual','measured','sensor','pressure a'))
    if ('fuel' in n or 'rail' in n or 'hpfp' in n or 'lpfp' in n) and 'pressure' in n:
        if ('low pressure' in n or 'low fuel' in n or 'low side' in n or 'lpfp' in n or 'fuel low' in n):
            return 'lpfp_target' if target else 'lpfp_actual'
        if 'rail' in n or 'high pressure' in n or 'high fuel' in n or 'fuel high' in n or 'hpfp' in n:
            if 'error' in n or 'deviation' in n: return 'rail_ecu_error'
            return 'rail_target' if target else 'rail_actual'
    if ('charge air pressure' in n or 'charge pressure' in n or 'boost pressure' in n):
        # Generic boost is ambiguous; require pressure qualifiers to classify absolute.
        if target: return 'boost_abs_target'
        if actual or 'absolute' in n: return 'boost_abs_actual'
    if 'manifold' in n and 'pressure' in n and ('absolute' in n or 'map' in n): return 'map_abs'
    if 'barometric' in n or ('ambient' in n and 'pressure' in n): return 'barometric'
    if 'lambda' in n:
        if target: return 'lambda_target'
        if ('sensor 1' in n or 'probe' in n or 'actual' in n or n=='lambda'): return 'lambda_actual'
    if ('equivalence ratio' in n) and target: return 'lambda_target'
    if 'fuel trim' in n and 'bank 2' not in n and 'secondary' not in n and 'sensor 2' not in n:
        if 'short term' in n or 'stft' in n: return 'stft'
        if 'long term' in n or 'ltft' in n: return 'ltft'
    if 'temperature' in n or ' temp' in n:
        if 'oil sump' in n: return 'oil_sump_temp'
        if 'transmission' in n or 'gearbox' in n or 'atf' in n: return 'atf_temp' if 'atf' in n else 'transmission_temp'
        if 'oil' in n and 'engine' in n: return 'oil_temp'
        if 'coolant' in n:
            if ('sensor 2' in n or 'temperature 2' in n or 'temperature b' in n): return 'coolant_temp_2'
            return 'coolant_temp'
        if 'charge' in n and ('air' in n or 'cooler' in n): return 'charge_air_temp'
        if 'intake air' in n: return 'iat'
        if 'ambient' in n: return 'ambient_temp'
        if 'catalyst' in n: return 'catalyst_temp'
    if 'ethanol' in n and ('percentage' in n or 'content' in n): return 'ethanol'
    if ('ignition' in n or 'timing' in n) and ('advance' in n or 'angle' in n): return 'ignition_timing'
    if 'accelerator pedal' in n: return 'pedal'
    if 'throttle' in n:
        return 'throttle_command' if target else ('relative_throttle' if 'relative' in n else 'throttle')
    if 'engine' in n and ('rpm' in n or 'speed' in n): return 'rpm'
    # Preserve unmapped sensors with stable slug and optional PID ID disambiguator.
    return 'raw_'+(n.replace(' ','_')[:100] or str(sensor_id or 'unknown'))

def normalize_unit(unit):
    s = unicodedata.normalize('NFKC',str(unit or '')).strip().replace('º','°')
    aliases={'psi':'psi','psia':'psi','psi(a)':'psi','psig':'psi','lb/in2':'psi',
    'kpa':'kPa','hpa':'hPa','mbar':'hPa','mpa':'MPa','bar':'bar','inhg':'inHg','in hg':'inHg',
    '°f':'°F','f':'°F','fahrenheit':'°F','deg f':'°F','°c':'°C','c':'°C','celsius':'°C','deg c':'°C',
    'rpm':'rpm','/min':'rpm','r/min':'rpm','1/min':'rpm','mph':'mph','km/h':'km/h','kph':'km/h',
    '%':'%','percent':'%','deg':'°','degree':'°','degrees':'°','°':'°','v':'V','volt':'V','volts':'V',
    'nm':'N·m','n·m':'N·m','n m':'N·m','lambda':'lambda','λ':'lambda','counts':'count','count':'count'}
    return aliases.get(s.lower(),s)

def normalize_signal(label,value,unit='',sensor_id=None):
    k=label_key(label,sensor_id)
    if not k or not math.isfinite(value): return None
    caption,known_unit=META.get(k,(str(label).strip() or k,''))
    # Only known custom sensor formulas/recognized explicit unit labels imply missing units.
    u=normalize_unit(unit) or normalize_unit(known_unit)
    v=float(value)
    if k in PRESSURE_KEYS:
        factors={'psi':1,'kPa':.14503773773,'hPa':.014503773773,'MPa':145.03773773,'bar':14.503773773,'inHg':.49115415223}
        if u in factors: v*=factors[u];u='psi'
    elif k in TEMP_KEYS or k=='coolant_temp_2':
        if u=='°C':v=v*1.8+32;u='°F'
    elif k=='speed' and u=='km/h': v*=.621371192;u='mph'
    elif u=='N·m':v*=.7375621493;u='lb-ft'
    elif k.startswith('lambda_') and (u in ('','lambda')):u='lambda'
    if not u and k=='rpm':u='rpm'
    # An unmapped sensor can exist in any units; don't aggregate incompatible units.
    if k.startswith('raw_') or (k in PRESSURE_KEYS and u!='psi') or (k in TEMP_KEYS and u!='°F'):
        if u:k+='__'+(norm_name(u).replace(' ','_') or 'unit')
        elif k in PRESSURE_KEYS or k in TEMP_KEYS:k+='__unit_unknown'
    return k,caption,u,v

# BRC exports values in internal units rather than the UI's chosen display
# units. These codes were checked against real logs and displayed values on
# this vehicle. Do not infer unverified codes.
BRC_UNITS={5:'kPa',69:'hPa',74:'MPa',15:'°C',13:'N·m',14:'%',6:'rpm',7:'°'}

def is_native_brc_speed(reading,definition):
    """Recognize this profile's native integer SAE 01 0D speed, not a global code map.

    The recorded definition (ID 13 / code 1 / Vehicle speed / Speed) and
    integer raw values match 01 0D's unsigned km/h convention. Their integral
    also agrees with the app-derived distance counter in a real recording.
    Do not extend the code-1 rule to other labels or explicitly labeled units.
    """
    value=reading.get('value')
    return (
        reading.get('sensor_id')==13 and definition.get('format_code')==1
        and norm_name(definition.get('label'))=='vehicle speed'
        and norm_name(definition.get('short_name'))=='speed'
        and norm_name(reading.get('label'))=='vehicle speed'
        and not normalize_unit(definition.get('unit'))
        and not normalize_unit(reading.get('unit'))
        and isinstance(value,(float,int)) and math.isfinite(value)
        and 0<=value<=255 and float(value).is_integer()
    )

def normalize_brc_signal(reading,definition):
    sid=reading['sensor_id']
    fallback=definition.get('unit') or reading.get('unit')
    if sid in (100001,100002,100003,100004):
        unit=ID_MAP[sid][2]
    elif is_native_brc_speed(reading,definition):
        unit='km/h'
    else:
        unit=BRC_UNITS.get(definition.get('format_code'),fallback)
    if sid in (69,92):
        # Native channels are gasoline-referenced AFR on this profile,
        # not the custom calculated lambda channels.
        return ('afr_gasoline_'+str(sid),reading['label']+' (gasoline AFR)','AFR',float(reading['value']))
    if sid==900:
        return ('raw_rpm_x1000',reading['label'],'×1000 rpm',float(reading['value']))
    normalized=normalize_signal(reading['label'],reading['value'],unit,sid)
    if normalized and normalized[2]=='N·m':
        key,label,_,value=normalized
        return key,label,'lb-ft',value*.7375621493
    return normalized
