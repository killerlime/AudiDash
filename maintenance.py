"""Stock maintenance baseline; logged history and owner overrides are explicit."""
import datetime as dt
import calendar

AUDI='https://static.nhtsa.gov/odi/tsbs/2017/MC-10153113-9999.pdf'
SCHEDULE=[
 {'service':'Engine oil & filter','miles':10000,'months':12,'source':AUDI},
 {'service':'Spark plugs','miles':40000,'months':72,'source':AUDI},
 {'service':'Brake fluid','miles':None,'months':24,'source':AUDI},
 {'service':'Cabin air filter','miles':20000,'months':24,'source':AUDI},
]
ALIASES={
 'Engine oil & filter':('oil change','oil and filter','engine oil','engine oil filter','oil filter','engine oil & filter'),
 'Spark plugs':('spark plugs','spark plug','plugs'),
 'Brake fluid':('brake fluid','brake fluid flush','brake flush'),
 'Cabin air filter':('cabin air filter','cabin filter','pollen filter','dust and pollen filter'),
}

def dealer_evidence(visits,today):
    """Map only exact documented work labels to scheduled categories.

    This is read-only evidence for due calculations, not editable maintenance
    records. An inspection or a generic service visit is not evidence of a
    fluid change, and neither engine oil nor an oil filter alone proves both.
    """
    out=[]
    if not isinstance(visits,list):return out
    for visit in visits:
        if not isinstance(visit,dict):continue
        date=visit.get('date')
        if not isinstance(date,str):continue
        try:
            parsed=dt.date.fromisoformat(date)
            if parsed.isoformat()!=date or parsed>today or parsed.year<1980:continue
        except ValueError:continue
        services=visit.get('services')
        if not isinstance(services,list):continue
        names={s.strip().casefold() for s in services if isinstance(s,str) and s.strip()}
        categories=[]
        if {'engine oil','oil filter replacement'}<=names:
            categories.append('Engine oil & filter')
        if 'spark plugs' in names:categories.append('Spark plugs')
        if 'cabin filter replacement' in names:categories.append('Cabin air filter')
        if names.intersection({'brake fluid','brake fluid change','brake fluid replacement','brake fluid change/replacement'}):
            categories.append('Brake fluid')
        odo=visit.get('odometer')
        # The imported history uses miles. Do not convert, guess or copy a
        # malformed/fractional reading into the current vehicle profile.
        if type(odo) not in (int,float) or not 0<=odo<=10000000 or int(odo)!=odo:
            odo=None
        else:odo=int(odo)
        dealer=visit.get('dealer')
        if not isinstance(dealer,str):dealer=None
        else:dealer=dealer.strip()[:200] or None
        for service in categories:
            out.append({'date':date,'odometer':odo,'service':service,'dealer':dealer,
                        'last_service_source':'myAudi dealer history'})
    return out

def schedule(vehicle):
    custom=vehicle.get('schedule_overrides') or {}
    out=[]
    for item in SCHEDULE:
        base=dict(item)
        owner=custom.get(item['service'],{})
        if owner:
            base.update({k:owner[k] for k in ('miles','months') if k in owner})
            base['source']='Owner override (stock baseline: '+str(item['source'])+')'
        out.append(base)
    return out

def add_months(date,months):
    y,m=divmod(date.year*12+date.month-1+months,12)
    return date.replace(year=y,month=m+1,day=min(date.day,calendar.monthrange(y,m+1)[1]))

def due_status(vehicle,records,today=None,dealer_history=None):
    today=today or dt.date.today()
    current_odo=vehicle.get('odometer')
    estimate=vehicle.get('odometer_estimated') is True
    mile_margin=vehicle.get('reminder_miles',500)
    day_margin=vehicle.get('reminder_days',30)
    dealer_records=dealer_evidence(dealer_history,today)
    out=[]
    for item in schedule(vehicle):
        service=item['service']
        local_matches=[{**r,'last_service_source':'Owner maintenance log'} for r in records
                       if r.get('service','').strip().lower() in ALIASES[service]]
        matches=local_matches+[r for r in dealer_records if r['service']==service]
        first={**item,'status':'unknown','status_label':'Unknown','status_estimated':False,
               'miles_remaining_estimated':False,'detail':('No matching completed service in your records or documented myAudi dealer history.'
                  if dealer_history else 'No matching completed service in your records.')}
        if not matches:
            out.append(first);continue
        # Newest documentary date wins. On equal dates keep the owner's log,
        # and retain the prior tie-break by local record ID. Dealer evidence
        # has no invented maintenance record ID.
        last=max(matches,key=lambda r:(r['date'],r['last_service_source']=='Owner maintenance log',r.get('id',0)))
        miles_left=None;days_left=None;parts=[];known=[]
        if item['miles'] is not None:
            if current_odo is not None and last.get('odometer') is not None and current_odo>=last['odometer']:
                target=last['odometer']+item['miles'];miles_left=target-current_odo
                prefix='Approx. ' if estimate else ''
                parts.append(f'{prefix}{abs(miles_left):,.0f} mi '+('remaining' if miles_left>=0 else 'past interval'))
                known.append(miles_left)
            elif estimate and current_odo is not None:
                parts.append('mileage status unknown (current odometer is estimated)')
            else:parts.append('mileage status unknown')
        if item['months'] is not None:
            target=add_months(dt.date.fromisoformat(last['date']),item['months'])
            days_left=(target-today).days
            parts.append(f'{abs(days_left)} days '+('remaining' if days_left>=0 else 'past interval'))
            known.append(days_left)
        if miles_left is not None and miles_left<=0 or days_left is not None and days_left<=0:status='overdue'
        elif miles_left is not None and miles_left<=mile_margin or days_left is not None and days_left<=day_margin:status='due_soon'
        elif known and (item['miles'] is None or miles_left is not None) and (item['months'] is None or days_left is not None):status='current'
        else:status='unknown'
        # If the calendar alone establishes the same due state, the state is
        # not estimated even when the mileage figure is. A more severe state
        # based only on estimated mileage must be explicitly qualified.
        mileage_estimated=estimate and miles_left is not None
        status_estimated=False
        if mileage_estimated:
            if status=='overdue':
                status_estimated=not (days_left is not None and days_left<=0)
            elif status=='due_soon':
                status_estimated=not (days_left is not None and days_left<=day_margin)
            elif status=='current':
                status_estimated=True
        status_label={'overdue':'Overdue','due_soon':'Due soon','current':'Current','unknown':'Unknown'}[status]
        if status_estimated:status_label='Estimated '+status_label.lower()
        if mileage_estimated:
            parts.append('status based on estimated mileage; confirm the odometer' if status_estimated
                         else 'mileage based on estimated odometer')
        if last['last_service_source']=='myAudi dealer history':
            detail=f"Last documented {last['date']} (myAudi dealer history); any unlogged later work is unknown."
        else:
            detail=f"Last recorded {last['date']} (Owner maintenance log)."
        out.append({**item,'status':status,'status_label':status_label,'status_estimated':status_estimated,
                    'miles_remaining_estimated':mileage_estimated,'detail':'; '.join(parts)+'. '+detail if parts else detail,
                    'last_service_id':last.get('id'),'last_service_source':last['last_service_source'],
                    'last_service_date':last['date'],'last_service_odometer':last.get('odometer'),
                    'last_service_dealer':last.get('dealer'),'miles_remaining':miles_left,'days_remaining':days_left})
    return out
