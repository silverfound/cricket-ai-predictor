
#!/usr/bin/env python3
"""One-request-per-run feed snapshot generator; inference math mirrors existing main.py."""
import json, os
from datetime import datetime, timezone
from pathlib import Path
try:
    from scripts.result_archive import merge_recent_results
    from scripts.team_identity import canonical_team_name, fixture_teams_equivalent, history_team_key, resolve_fixture_team, team_gender, team_names_equivalent
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from result_archive import merge_recent_results
    from team_identity import canonical_team_name, fixture_teams_equivalent, history_team_key, resolve_fixture_team, team_gender, team_names_equivalent
import joblib, numpy as np, pandas as pd, requests
# Support both direct script execution (python scripts/update_matches.py) and
# package execution/imports (python -m scripts.update_matches).
try:
    from scripts.prediction_formats import match_type, elo_win_probability, is_t10_format, binary_class_probabilities
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from prediction_formats import match_type, elo_win_probability, is_t10_format, binary_class_probabilities
API_KEY=os.environ.get("RAPIDAPI_KEY")
try:
    from scripts.provider_fallbacks import fetch_cricketdata, fetch_highlightly, fetch_live_line_advance, merge_fixture_coverage, fetch_cricketdata_match_info, should_refresh_cricketdata_enrichment, should_fetch_match_info_enrichment, is_indian_domestic_fixture
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from provider_fallbacks import fetch_cricketdata, fetch_highlightly, fetch_live_line_advance, merge_fixture_coverage, fetch_cricketdata_match_info, should_refresh_cricketdata_enrichment, should_fetch_match_info_enrichment, is_indian_domestic_fixture
MODELS=joblib.load("cricket_ensemble_modern.joblib")
ELO=joblib.load("latest_elo_ratings.joblib")
MAPPINGS=joblib.load("category_mappings.joblib")
TOSS_STATS=joblib.load("toss_stats.joblib")

# The checkpoint scenario model is a separate artifact and runtime. The
# original Colab-trained ensemble above remains unchanged and is still used
# only for its existing pre/post-toss predictions.
try:
    from scripts.checkpoint_scenario_runtime import load_checkpoint_model, build_match_scenario_payload
except ModuleNotFoundError as exc:
    if exc.name != "scripts":
        raise
    from checkpoint_scenario_runtime import load_checkpoint_model, build_match_scenario_payload
CHECKPOINT_MODEL_PATH=os.environ.get("CHECKPOINT_MODEL_PATH", "").strip()
CHECKPOINT_REPORT_PATH=os.environ.get("CHECKPOINT_REPORT_PATH", "").strip()
CHECKPOINT_MODEL=load_checkpoint_model(CHECKPOINT_MODEL_PATH, CHECKPOINT_REPORT_PATH) if CHECKPOINT_MODEL_PATH else None
if CHECKPOINT_MODEL_PATH and CHECKPOINT_MODEL is None:
    raise SystemExit("Separate checkpoint scenario model could not be loaded.")
HISTORY_PATH=Path("data/cricsheet_match_history_2024_2026.json")
if not HISTORY_PATH.exists(): raise SystemExit(f"Required historical data file missing: {HISTORY_PATH}")
HISTORY=json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
if not HISTORY: raise SystemExit("Historical data file is empty; refusing default-form predictions.")
DEFAULT_ELO=1500
def get_elo(name):
    canonical = canonical_team_name(name)
    if canonical in ELO: return ELO[canonical]
    for key in ELO:
        if team_names_equivalent(key, canonical): return ELO[key]
    return DEFAULT_ELO
def get_toss_rates(venue, decision):
    v=str(venue).split(',')[0].strip()
    tot=TOSS_STATS['v_tw_tot'].get(v,0); win=TOSS_STATS['v_tw_wins'].get(v,0)
    tw=win/tot if tot>0 else 0.5
    if decision=='bat':
        dt=TOSS_STATS['v_bat_tot'].get(v,0); dw=TOSS_STATS['v_bat_wins'].get(v,0)
    else:
        dt=TOSS_STATS['v_fld_tot'].get(v,0); dw=TOSS_STATS['v_fld_wins'].get(v,0)
    return tw, (dw/dt if dt>0 else 0.5)
def _team_key(name):
    # Gender is filtered independently; this bridges Cricsheet's occasional
    # omission of the Women suffix without allowing male/female fixture mixing.
    return history_team_key(name)

def _history_format(value):
    s=str(value or "").upper()
    if s in {"T20","IT20"}: return "T20"
    if s in {"ODI","ODM"}: return "ODI"
    if s in {"TEST","MDM"}: return "Test"
    return s

def _fixture_gender(t1,t2):
    return "female" if "female" in {team_gender(t1), team_gender(t2)} else "male"

def _prior_matches(t1,t2,fmt,venue,gender,cutoff):
    a,b=_team_key(t1),_team_key(t2)
    target_format=_history_format(fmt)
    v=str(venue or "").split(",")[0].strip().casefold()
    found=[]
    for match in HISTORY:
        if not match.get("winner") or str(match.get("date","")) >= cutoff:
            continue
        if match.get("gender","male") != gender:
            continue
        if _history_format(match.get("match_type")) != target_format:
            continue
        names=match.get("teams") or []
        if len(names)!=2:
            continue
        keys=[_team_key(x) for x in names]
        if a in keys or b in keys:
            found.append(match)
    return sorted(found,key=lambda x:x.get("date",""),reverse=True),a,b,v

def _form_rate(matches, team_key, limit=5):
    played=matches[:limit]
    if not played:
        return 0.5
    wins=sum(1 for m in played if _team_key(m.get("winner"))==team_key)
    return float(wins/len(played))

def get_match_features(fmt,t1,t2,venue,cutoff=None,gender=None):
    cutoff=cutoff or datetime.now(timezone.utc).date().isoformat()
    gender=str(gender or _fixture_gender(t1,t2)).casefold()
    prior,a,b,v=_prior_matches(t1,t2,fmt,venue,gender,cutoff)
    t1_matches=[m for m in prior if a in [_team_key(x) for x in m.get("teams",[])]]
    t2_matches=[m for m in prior if b in [_team_key(x) for x in m.get("teams",[])]]
    h2h=[m for m in prior if {a,b}=={_team_key(x) for x in m.get("teams",[])}]
    venue_t1=[m for m in t1_matches if str(m.get("venue","")).split(",")[0].strip().casefold()==v]
    venue_t2=[m for m in t2_matches if str(m.get("venue","")).split(",")[0].strip().casefold()==v]
    h2h_recent=h2h[:10]
    h2h_ratio=(sum(1 for m in h2h_recent if _team_key(m.get("winner"))==a)/len(h2h_recent)) if h2h_recent else 0.5
    return (_form_rate(t1_matches,a),_form_rate(t2_matches,b),float(h2h_ratio),
            _form_rate(venue_t1,a),_form_rate(venue_t2,b))

def calculate_prediction(fmt,t1,t2,venue,toss_winner,toss_decision,gender='male',match_date=None):
    t1,t2=canonical_team_name(t1),canonical_team_name(t2)
    toss_winner=canonical_team_name(toss_winner)
    e1,e2=get_elo(t1),get_elo(t2); toss_t1=1 if team_names_equivalent(toss_winner,t1) else 0
    # T10 has no dedicated training data/artifact in this repository. Keep it
    # out of the T20 ensemble and use a clearly disclosed Elo-only estimate.
    if is_t10_format(fmt) or str(fmt).strip().casefold() == "unknown":
        # Never route unsupported formats through the T20-trained ensemble.
        elo_p1=elo_win_probability(e1,e2)
        return elo_p1,1.0-elo_p1,True
    venue_clean=str(venue).split(',')[0].strip()
    form1,form2,h2h,venue1,venue2=get_match_features(fmt,t1,t2,venue_clean,cutoff=match_date,gender=gender)
    # Keep the exact 13-column training schema and its original order.
    row={'match_type':str(fmt),'team1':str(t1),'team2':str(t2),'venue':str(venue_clean),'toss_decision':str(toss_decision),
         'team1_elo':float(e1),'team2_elo':float(e2),'toss_win_team1':int(toss_t1),
         'team1_form':form1,'team2_form':form2,'h2h_team1_ratio':h2h,
         'venue_form_t1':venue1,'venue_form_t2':venue2}
    try:
        df=pd.DataFrame([row])
        for col in ['match_type','team1','team2','venue','toss_decision']:
            if df[col].iloc[0] not in MAPPINGS[col]: df[col]="__UNKNOWN__"
            cats=list(MAPPINGS[col])
            if "__UNKNOWN__" not in cats: cats.append("__UNKNOWN__")
            df[col]=pd.Categorical(df[col],categories=cats)

        # Each immutable artifact carries its own training feature schema.
        # The former code passed all 13 engineered columns to both models;
        # the LightGBM artifact was trained with 11 and rejected inference.
        def model_input(model, frame, label):
            names=getattr(model,"feature_names_",None)
            if names is None or len(names)==0:
                names=getattr(model,"feature_name_",None)
            if names is None or len(names)==0:
                method=getattr(model,"feature_name",None)
                names=method() if callable(method) else None
            if names is None or len(names)==0:
                raise ValueError(f"{label} artifact does not expose its training feature names")
            names=list(names)
            missing=[name for name in names if name not in frame.columns]
            if missing:
                raise ValueError(f"{label} requires unavailable trained features: {missing}")
            return frame.loc[:,names]

        cat_model=MODELS['cat']; lgb_model=MODELS['lgb']
        cat_frame=model_input(cat_model,df,"CatBoost")
        lgb_frame=model_input(lgb_model,df,"LightGBM")
        cat_p1,cat_p0=binary_class_probabilities(cat_model,cat_frame)
        lgb_p1,lgb_p0=binary_class_probabilities(lgb_model,lgb_frame)
        p1=(cat_p1+lgb_p1)/2.0
        p0=(cat_p0+lgb_p0)/2.0
        return float(p1),float(p0),False
    except Exception as exc:
        print(f"Fallback model inference: {type(exc).__name__}")
        exp=1/(1+10**((e2-e1)/400))
        return exp,1-exp,True

def _canonical_toss(item):
    winner = item.get("toss_winner") or item.get("tossWinner") or item.get("toss_won")
    decision = item.get("toss_decision") or item.get("tossDecision") or item.get("tossChoice")
    toss_obj = item.get("toss")
    if isinstance(toss_obj, dict):
        winner = winner or toss_obj.get("winner") or toss_obj.get("tossWinner")
        decision = decision or toss_obj.get("decision") or toss_obj.get("choice")
    elif isinstance(toss_obj, str):
        raw_toss = toss_obj.strip()
        for name in ((item.get("teama") or {}).get("name", ""),
                     (item.get("teamb") or {}).get("name", "")):
            if name and name.casefold() in raw_toss.casefold():
                winner = winner or name
        if "bat" in raw_toss.casefold(): decision = decision or "bat"
        elif "bowl" in raw_toss.casefold() or "field" in raw_toss.casefold():
            decision = decision or "field"
    winner = str(winner or "").strip()
    raw = str(decision or "").strip().casefold()
    if raw in {"bat", "batting", "elected to bat", "choose to bat"}: raw = "bat"
    elif raw in {"bowl", "bowling", "field", "fielding", "elected to field", "elected to bowl", "choose to bowl"}: raw = "field"
    else: raw = ""
    teams = [str((item.get(k) or {}).get("name") or "").strip() for k in ("teama", "teamb")]
    if winner and all(teams):
        winner = resolve_fixture_team(winner, teams[0], teams[1])
    else:
        winner = ""
    return {"winner": winner, "decision": raw} if winner and raw else None




def _merge_provider_enrichment(primary_items, cricketdata_items):
    """Merge unambiguous same-fixture score/team/toss details; preserve source names."""
    def fixture_names(item):
        return [str((item.get(key) or {}).get("name") or "").strip()
                for key in ("teama", "teamb")]

    def same_fixture(primary, candidate):
        if _history_format(primary.get("format_str")) != _history_format(candidate.get("format_str")):
            return False
        primary_names = fixture_names(primary)
        candidate_names = fixture_names(candidate)
        if not all(primary_names) or not all(candidate_names):
            return False
        return fixture_teams_equivalent(*primary_names, *candidate_names)

    merged = 0
    for item in primary_items:
        matches = [candidate for candidate in (cricketdata_items or [])
                   if same_fixture(item, candidate)]
        if len(matches) != 1: continue
        extra = matches[0]
        for field in ("score", "team_info", "scorecard", "toss_winner", "toss_decision"):
            if extra.get(field) not in (None, "", [], {}):
                item[field] = extra[field]
        item["cricketdata_enriched"] = True
        merged += 1
    return merged


def make_prediction(m):
    raw1=(m.get('teama') or {}).get('name') or ''; raw2=(m.get('teamb') or {}).get('name') or ''
    if not raw1 or not raw2: return None
    t1=canonical_team_name(raw1); t2=canonical_team_name(raw2)
    if not t1 or not t2 or team_names_equivalent(t1, t2): return None
    venue=(m.get('venue') or {}).get('name') or ''; fmt=match_type(m.get('format_str'))
    gender=_fixture_gender(t1,t2)
    match_date=datetime.fromtimestamp(int(m.get('timestamp_start') or 0),timezone.utc).date().isoformat() if m.get('timestamp_start') else datetime.now(timezone.utc).date().isoformat()
    p1s=[];p2s=[];fallback=False;post={}
    for side,winner in [('t1',t1),('t2',t2)]:
        for decision in ('bat','field'):
            p1,p2,fb=calculate_prediction(fmt,t1,t2,venue,winner,decision,gender=gender,match_date=match_date)
            p1s.append(p1);p2s.append(p2);fallback=fallback or fb
            post[f'{side}_{decision}']={t1:f'{p1*100:.2f}%',t2:f'{p2*100:.2f}%'}
    return {'pre':{t1:f'{np.mean(p1s)*100:.2f}%',t2:f'{np.mean(p2s)*100:.2f}%'},
            'post_toss':post,'actual_toss':_canonical_toss(m),'is_default':fallback}
def main():
    # Primary feed remains first choice. Secondary providers are called only
    # when the primary request is unavailable, malformed, or returns no fixtures.
    today=datetime.now(timezone.utc).date()
    start_date=today.isoformat()
    end_date=today.isoformat()
    date_range=start_date
    per_page=100
    items=[]
    cricketdata_items=None
    total_pages=1
    expected_total=0
    provider_total_items=0
    provider_name="Highlightly"
    primary_error=None

    # Highlightly is the only change to provider priority. Keep existing
    # providers as fallbacks and leave prediction/filtering logic untouched.
    try:
        items=fetch_highlightly()
        if not isinstance(items,list) or not items or not all(isinstance(item,dict) for item in items):
            raise ValueError("Highlightly returned no valid fixture list")
        if len(items)>100:
            raise ValueError(f"Highlightly returned {len(items)} fixtures, exceeding the requested 100-match cap")
        provider_total_items=len(items)
        response={'items':items,'total_items':len(items),'total_pages':1,
                  'fetched_pages':1,'provider':provider_name}
    except Exception as exc:
        primary_error=type(exc).__name__
        items=[]
        print(f"Highlightly primary unavailable ({primary_error}); trying Cricket Live Line Advance backup.")

    # Existing Cricket Live Line Advance pagination remains unchanged as backup.
    if not items and API_KEY:
        try:
            base_url='https://cricket-live-line-advance.p.rapidapi.com/matches'
            headers={'X-RapidAPI-Key':API_KEY,'X-RapidAPI-Host':'cricket-live-line-advance.p.rapidapi.com'}
            params={'date':date_range,'per_paged':per_page,'paged':1}
            r=requests.get(base_url,params=params,headers=headers,timeout=25)
            r.raise_for_status()
            payload=r.json()
            response=payload.get('response') if isinstance(payload,dict) else None
            first_items=response.get('items') if isinstance(response,dict) else None
            if not isinstance(first_items,list) or not first_items or not all(isinstance(item,dict) for item in first_items):
                raise ValueError('backup response missing a valid non-empty response.items list')
            total_pages=int(response.get('total_pages') or 1)
            expected_total=int(response.get('total_items') or len(first_items))
            if total_pages<1 or total_pages>2:
                raise ValueError(f'backup returned unsupported page count: {total_pages}')
            items=list(first_items)
            if total_pages==2:
                page2_params={'date':date_range,'per_paged':per_page,'paged':2}
                r2=requests.get(base_url,params=page2_params,headers=headers,timeout=25)
                r2.raise_for_status()
                payload2=r2.json()
                response2=payload2.get('response') if isinstance(payload2,dict) else None
                second_items=response2.get('items') if isinstance(response2,dict) else None
                if not isinstance(second_items,list) or not all(isinstance(item,dict) for item in second_items):
                    raise ValueError('backup page 2 missing a valid response.items list')
                if int(response2.get('total_pages') or 1)!=total_pages or int(response2.get('total_items') or expected_total)!=expected_total:
                    raise ValueError('backup pagination metadata changed between pages')
                items.extend(second_items)
            if len(items)!=expected_total:
                raise ValueError(f'backup incomplete feed: fetched {len(items)} of {expected_total}')
            match_ids=[str(item.get('match_id') or item.get('id') or item.get('matchId')) for item in items
                       if isinstance(item,dict) and (item.get('match_id') is not None or item.get('id') is not None or item.get('matchId') is not None)]
            if match_ids and (len(match_ids)!=len(items) or len(set(match_ids))!=len(match_ids)):
                raise ValueError('backup pages contain missing or duplicate match IDs')
            response=dict(response)
            provider_total_items=response.get('total_items',len(items))
            response['fetched_pages']=total_pages
            response['items']=items
            provider_name="Cricket Live Line Advance"
        except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
            print(f"Cricket Live Line Advance backup unavailable: {type(exc).__name__}; trying CricketData.")
            items=[]

    if not items:
        try:
            cricketdata_items=fetch_cricketdata()
            items=cricketdata_items
            provider_name="CricketData"
        except Exception as exc:
            raise SystemExit(
                "All fixture providers are unusable. "
                f"Highlightly={primary_error or 'not selected'}, "
                f"CricketData={type(exc).__name__}; prior snapshot left untouched."
            ) from exc

    # Highlightly and Live Line Advance are the two primary coverage feeds.
    # Supplemental failures are non-fatal: retain the already validated feed.
    if provider_name == "Highlightly" and API_KEY:
        try:
            live_line_items = fetch_live_line_advance(date_range)
            added_count = merge_fixture_coverage(items, live_line_items)
            print(f"Live Line Advance coverage: {added_count} missing fixture(s) added; "
                  f"{len(live_line_items)} supplemental fixtures checked.")
        except Exception as exc:
            print(f"Live Line Advance supplemental feed unavailable: {type(exc).__name__}; "
                  "Highlightly fixtures retained.")

    # Preserve existing scheduled CricketData enrichment for the legacy
    # Cricket Live Line Advance backup; no new enrichment calls are added.
    secondary_enrichment_due = should_refresh_cricketdata_enrichment()
    if (provider_name == "Cricket Live Line Advance"
            and os.getenv("CRICKETDATA_API_KEY", "").strip()
            and secondary_enrichment_due):
        try:
            cricketdata_items = fetch_cricketdata()
            merged_count = _merge_provider_enrichment(items, cricketdata_items)
            print(f"CricketData enrichment: {merged_count} unambiguous fixture(s) matched.")
        except Exception as exc:
            print(f"CricketData enrichment unavailable: {type(exc).__name__}; primary feed retained.")

    if cricketdata_items and should_fetch_match_info_enrichment(provider_name, secondary_enrichment_due):
        active = [x for x in cricketdata_items
                  if (x.get("provider_metadata") or {}).get("matchStarted")
                  and not _canonical_toss(x)]
        if active:
            candidate = active[0]
            try:
                detail = fetch_cricketdata_match_info(candidate.get("match_id"))
                detail_fixture = dict(candidate)
                detail_fixture["toss_winner"] = detail.get("tossWinner") or detail.get("toss_winner")
                detail_fixture["toss_decision"] = detail.get("tossChoice") or detail.get("tossDecision")
                detail_fixture["score"] = detail.get("score", detail_fixture.get("score"))
                detail_fixture["scorecard"] = detail.get("scorecard", detail_fixture.get("scorecard"))
                _merge_provider_enrichment(items, [detail_fixture])
                print("CricketData match-info enrichment: one active fixture checked.")
            except Exception as exc:
                print(f"CricketData match-info unavailable: {type(exc).__name__}; toss data not fabricated.")

    if not items:
        raise SystemExit('All providers returned zero usable fixtures; prior snapshot left untouched.')
    if provider_name != "Cricket Live Line Advance":
        total_pages=1
        provider_total_items=len(items)
        response={'items':items,'total_items':len(items),'total_pages':1,
                  'fetched_pages':1,'provider':provider_name}
    print(f"Fixture source selected: {provider_name} ({len(items)} normalized fixtures).")

    # Exclude Indian local/domestic competitions from every provider feed.
    provider_raw_count = len(items)
    india_domestic_count = sum(1 for item in items if is_indian_domestic_fixture(item))
    items = [item for item in items if not is_indian_domestic_fixture(item)]
    print(f"India domestic filter: {india_domestic_count} local fixture(s) excluded.")

    # Keep only formats/team levels represented by the trained prediction model.
    def is_untrained_fixture(item):
        fmt=str(item.get('format_str') or '').strip().lower()
        # Exclude List A and all Test/First-Class fixtures from the live feed.
        if fmt in {'list a', 'list-a', 'list a cricket'}:
            return True
        if 'test' in fmt or 'first class' in fmt or 'first-class' in fmt:
            return True
        # Do not infer team level from franchise/team names (e.g. "Lions",
        # "A", or "Youth"). Names are not reliable metadata and can exclude
        # legitimate franchise fixtures. Eligibility is determined by the
        # provider's explicit match-format fields above, not team-name text.
        return False

    raw_count=len(items)
    items=[item for item in items if not is_untrained_fixture(item)]
    if not items:
        raise SystemExit('All provider fixtures were excluded by training-eligibility filters; prior snapshot left untouched.')
    for item in items:
        # Preserve the primary provider's league identity for the separate
        # checkpoint model; the legacy prediction path does not consume it.
        metadata = item.get("provider_metadata") or {}
        if not isinstance(metadata, dict):
            metadata = {}
        for field in ("competition", "league", "tournament"):
            value = item.get(field)
            if isinstance(value, str) and value.strip():
                item[field] = {"name": value.strip(), "title": value.strip()}
        if not item.get("league"):
            league = metadata.get("league")
            if isinstance(league, dict):
                league_name = league.get("name") or league.get("title") or league.get("shortName")
                if league_name:
                    item["league"] = {"name": str(league_name), "title": str(league_name)}
            elif league:
                item["league"] = {"name": str(league), "title": str(league)}
        pred=make_prediction(item)
        if pred: item['ai_prediction']=pred
        if CHECKPOINT_MODEL is not None:
            # Sidecar output only: do not overwrite or feed back into ai_prediction.
            item['checkpoint_ai_prediction']=build_match_scenario_payload(item, CHECKPOINT_MODEL)
    filtered_out_count=provider_raw_count-len(items)
    response['items']=items
    response['provider_total_items']=provider_total_items
    response['filtered_out_items']=filtered_out_count
    output={'updated_at':datetime.now(timezone.utc).isoformat(),
            'provider_date_start':start_date,'provider_date_end':end_date,
            'provider_total_items':provider_total_items,
            'provider':provider_name,
            'filtered_out_items':filtered_out_count,
            'provider_total_pages':total_pages,'response':response}
    Path('data').mkdir(exist_ok=True)
    # Keep completed fixtures across provider feed rollovers. The archive is
    # rebuilt from its previous contents, the prior snapshot, and this feed.
    archive_path=Path('data/recent_results.json')
    previous_snapshot_path=Path('data/matches.json')
    try:
        existing_archive=json.loads(archive_path.read_text(encoding='utf-8')) if archive_path.exists() else {}
    except (OSError, ValueError):
        existing_archive={}
    try:
        previous_snapshot=json.loads(previous_snapshot_path.read_text(encoding='utf-8')) if previous_snapshot_path.exists() else {}
        previous_items=(previous_snapshot.get('response') or {}).get('items', [])
    except (OSError, ValueError, AttributeError):
        previous_items=[]
    recent_archive=merge_recent_results(items, previous_items, existing_archive)
    archive_path.write_text(json.dumps(recent_archive,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    Path('data/matches.json').write_text(json.dumps(output,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    print(f'Generated snapshot with {len(items)} eligible fixtures (filtered {filtered_out_count} of {provider_raw_count} API fixtures) across {start_date} to {end_date} using {total_pages} provider page(s).')
if __name__=='__main__': main()
