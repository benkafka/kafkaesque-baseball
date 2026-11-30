# Living Ahead: pulls every pitch of the 2025 and 2026 regular seasons from Baseball Savant
# and counts, for each pitcher, each team and the league:
#   - strike one, and how often 0-0 pitches go to the heart of the zone
#   - the "race to two": did he get to two strikes before two balls?
#   - how much of his time he spends in pitcher's counts vs hitter's counts
#   - expanding: once ahead (0-2, 1-2), does he leave the zone and get chases?
#   - "got got": the damage he allows on 0-0 pitches in the zone
# Saves raw counts (not rates) to living_ahead.json so the site can turn them into scores.
# Run from the repo root:  python3 build/living_ahead.py            (both seasons)
#                          python3 build/living_ahead.py 2026       (one season)
import datetime, io, json, os, sys, time
import urllib.request
import pandas as pd

SEASONS = {2025: ("2025-03-18", "2025-09-28"), 2026: ("2026-03-25", "2026-09-27")}
OUT = "living_ahead.json"
URL = ("https://baseballsavant.mlb.com/statcast_search/csv?all=true&hfPT=&hfAB=&hfGT=R%7C&hfPR=&hfZ=&hfStadium=&hfBBL=&hfNewZones="
       "&hfPull=&hfC=&hfSea={y}%7C&hfSit=&player_type=pitcher&hfOuts=&hfOpponent=&pitcher_throws=&batter_stands=&hfSA="
       "&game_date_gt={d}&game_date_lt={d}&hfMo=&hfTeam=&home_road=&hfRO=&position=&hfInfield=&hfOutfield=&hfInn=&hfBBT="
       "&hfFlag=&metric_1=&group_by=name&min_pitches=0&min_results=0&min_pas=0&sort_col=pitches&player_event_sort=api_p_release_speed"
       "&sort_order=desc&type=details")
KEEP = ["pitcher", "player_name", "game_pk", "at_bat_number", "pitch_number", "balls", "strikes", "description", "events",
        "zone", "plate_x", "plate_z", "sz_top", "sz_bot", "home_team", "away_team", "inning_topbot",
        "delta_run_exp", "woba_value", "woba_denom"]

BALLS = {"ball", "blocked_ball", "hit_by_pitch", "pitchout", "intent_ball", "automatic_ball"}
SWINGS = {"swinging_strike", "swinging_strike_blocked", "foul", "foul_tip", "hit_into_play", "foul_bunt", "missed_bunt", "bunt_foul_tip"}
XBH = {"double", "triple", "home_run"}


def fetch_day(y, d):
    url = URL.format(y=y, d=d)
    for attempt in range(5):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (kafkaesquebaseball.com data build)"})
            raw = urllib.request.urlopen(req, timeout=120).read().decode("utf-8-sig")
            if not raw.strip() or raw.lstrip().startswith("<"):
                return None
            df = pd.read_csv(io.StringIO(raw), low_memory=False)
            if df.empty or "pitcher" not in df.columns:
                return None
            return df[[c for c in KEEP if c in df.columns]]
        except Exception as e:
            print(f"  {d}: attempt {attempt + 1} failed ({e})")
            time.sleep(5 * (attempt + 1))
    print(f"  {d}: giving up")
    return None


def pull(y):
    start, end = (datetime.date.fromisoformat(x) for x in SEASONS[y])
    days, d = [], start
    while d <= end:
        days.append(d.isoformat()); d += datetime.timedelta(days=1)
    parts = []
    for i, day in enumerate(days):
        df = fetch_day(y, day)
        if df is not None:
            parts.append(df)
        if i % 20 == 0:
            print(f"{y}: {day}  ({sum(len(p) for p in parts):,} pitches so far)")
        time.sleep(1)
    df = pd.concat(parts, ignore_index=True)
    return df.drop_duplicates(["game_pk", "at_bat_number", "pitch_number"])


def summarize(df):
    df = df.copy()
    for c in ["balls", "strikes", "zone", "plate_x", "plate_z", "sz_top", "sz_bot", "delta_run_exp", "woba_value", "woba_denom", "pitch_number"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["desc"] = df["description"].fillna("")
    df["ev"] = df["events"].fillna("")
    df["team"] = df["home_team"].where(df["inning_topbot"] == "Top", df["away_team"])
    df["rv"] = -df["delta_run_exp"].fillna(0)                      # runs saved by the pitcher on this pitch
    df["strike"] = ~df["desc"].isin(BALLS)                        # called, swinging, foul or in play
    df["swing"] = df["desc"].isin(SWINGS)
    df["inzone"] = df["zone"].between(1, 9)
    df["outzone"] = df["zone"] >= 11
    h = (df["sz_top"] - df["sz_bot"]) / 6
    df["heart"] = (df["plate_x"].abs() <= 0.558) & (df["plate_z"] >= df["sz_bot"] + h) & (df["plate_z"] <= df["sz_top"] - h)
    df["c00"] = (df["balls"] == 0) & (df["strikes"] == 0)
    df["pcount"] = ((df["balls"] == 0) & (df["strikes"] >= 1)) | ((df["balls"] == 1) & (df["strikes"] == 2))
    df["hcount"] = ((df["balls"] >= 1) & (df["strikes"] == 0)) | ((df["balls"] >= 2) & (df["strikes"] == 1))
    df["ahead2"] = (df["strikes"] == 2) & (df["balls"] <= 1)
    df["bip"] = df["desc"] == "hit_into_play"
    df["got"] = df["c00"] & df["inzone"] & df["bip"]               # 0-0 pitch in the zone that was put in play
    df["xbh"] = df["ev"].isin(XBH)
    df["hr"] = df["ev"] == "home_run"

    # one row per plate appearance: who won the race to two
    # win = he reached two strikes with at most one ball; loss = two balls with at most one strike
    df["behind2"] = (df["balls"] >= 2) & (df["strikes"] <= 1)
    pa = df.groupby(["game_pk", "at_bat_number"]).agg(
        pitcher=("pitcher", "first"), team=("team", "first"),
        win=("ahead2", "any"), loss=("behind2", "any"),
        wn=("woba_value", "sum"), wd=("woba_denom", "sum"))

    df["f"] = df["c00"]; df["s1"] = df["c00"] & df["strike"]; df["z1"] = df["c00"] & df["inzone"]; df["h1"] = df["c00"] & df["heart"]
    df["pc"] = df["pcount"]; df["hc"] = df["hcount"]; df["ep"] = df["ahead2"]
    df["eo"] = df["ahead2"] & df["outzone"]; df["ec"] = df["eo"] & df["swing"]
    df["gz"] = df["got"]; df["gx"] = df["got"] & df["xbh"]; df["gh"] = df["got"] & df["hr"]
    df["gr"] = df["rv"].where(df["got"], 0.0)
    COLS = ["f", "s1", "z1", "h1", "pc", "hc", "ep", "eo", "ec", "rv", "gz", "gx", "gh", "gr"]

    def per(key):
        g = df.groupby(key)
        out = g[COLS].sum()
        out.insert(0, "p", g.size())
        pg = pa.groupby(key)
        out["pa"] = pg.size(); out["rw"] = pg["win"].sum(); out["rl"] = pg["loss"].sum()
        out["wn"] = pg["wn"].sum(); out["wd"] = pg["wd"].sum()
        return out

    P = per("pitcher")
    names = df.groupby("pitcher")["player_name"].first()
    team = df.groupby(["pitcher", "team"]).size().reset_index().sort_values(0).drop_duplicates("pitcher", keep="last").set_index("pitcher")["team"]
    T = per("team")

    # league: what a 0-0 pitch is worth by location, and what winning the race to two is worth
    z = df[df["c00"]].copy()
    z["loc"] = ["heart" if hh else ("edge" if iz else "out") for hh, iz in zip(z["heart"], z["inzone"])]
    L = {"loc00": {}}
    for k, g in z.groupby("loc"):
        L["loc00"][k] = {"n": int(len(g)), "strike": int(g["strike"].sum()), "rv": round(float(g["rv"].sum()), 2),
                         "bip": int(g["bip"].sum()), "xbh": int((g["bip"] & g["xbh"]).sum()), "hr": int((g["bip"] & g["hr"]).sum())}
    s1 = z[z["strike"]]; b1 = z[~z["strike"]]
    L["strike_vs_ball_00"] = {"strike_n": int(len(s1)), "ball_n": int(len(b1))}
    for k, m in [("win", pa["win"] & ~pa["loss"]), ("loss", pa["loss"] & ~pa["win"]), ("both", pa["win"] & pa["loss"]), ("neither", ~pa["win"] & ~pa["loss"])]:
        L.setdefault("race", {})[k] = {"pa": int(m.sum()), "wn": round(float(pa.loc[m, "wn"].sum()), 2), "wd": int(pa.loc[m, "wd"].sum())}
    L["pitches"] = int(len(df)); L["pa"] = int(len(pa))

    def rows(frame, label=None):
        res = {}
        for k, r in frame.iterrows():
            v = {c: (round(float(r[c]), 2) if c in ("rv", "gr", "wn") else int(r[c])) for c in frame.columns}
            if label is not None:
                v["n"] = str(label.get(k, "")); v["t"] = str(team.get(k, ""))
            res[str(int(k)) if label is not None else str(k)] = v
        return res
    return {"P": rows(P, names), "T": rows(T), "L": L}


def main():
    years = [int(a) for a in sys.argv[1:]] or sorted(SEASONS)
    data = {}
    if os.path.exists(OUT):
        try:
            data = json.load(open(OUT))
        except Exception:
            data = {}
    for y in years:
        print(f"Pulling {y} ...")
        df = pull(y)
        print(f"{y}: {len(df):,} pitches. Counting ...")
        data[str(y)] = summarize(df)
        print(f"{y}: {len(data[str(y)]['P'])} pitchers, {len(data[str(y)]['T'])} teams")
    data["updated"] = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    json.dump(data, open(OUT, "w"), separators=(",", ":"))
    print("Saved", OUT, f"({os.path.getsize(OUT) / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
