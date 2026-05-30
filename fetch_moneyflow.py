# -*- coding: utf-8 -*-
"""增量资金流向抓取 - 支持随时中断续传"""
import sys, io, os, time, json
import pandas as pd
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from config import get_pro
pro = get_pro()

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
MF_DIR = os.path.join(DATA, "moneyflow")
DAILY_DIR = os.path.join(DATA, "daily")
os.makedirs(MF_DIR, exist_ok=True)

def main():
    # Read trade calendar
    cal = pd.read_csv(os.path.join(DATA, "trade_cal.csv"), dtype=str)
    trade_dates = cal["cal_date"].tolist()[:120]
    date_idx = {d: i for i, d in enumerate(trade_dates)}
    lookback = 5
    
    # Find all surge events from cached daily data
    pairs = set()
    surge_total = 0
    for f in os.listdir(DAILY_DIR):
        if not f.endswith('.csv'): continue
        df = pd.read_csv(os.path.join(DAILY_DIR, f), dtype={"ts_code": str})
        mask = df["ts_code"].str.match(r"^(60|00)\d{4}\.(SH|SZ)$")
        surge = df[mask & (df["pct_chg"] >= 8.0)]
        for _, sr in surge.iterrows():
            ts_code = str(sr["ts_code"])
            surge_date = str(sr["trade_date"])
            pairs.add((ts_code, surge_date))
            idx = date_idx.get(surge_date, -1)
            for j in range(1, lookback + 1):
                if idx + j < len(trade_dates):
                    pairs.add((ts_code, trade_dates[idx + j]))
        surge_total += len(surge)
    
    print(f"Surge events: {surge_total}")
    print(f"Unique (code,date) pairs needed: {len(pairs)}")
    
    # Count already cached
    cached = 0
    for ts_code, trade_date in pairs:
        if os.path.exists(os.path.join(MF_DIR, f"{ts_code}_{trade_date}.json")):
            cached += 1
    
    remaining = len(pairs) - cached
    print(f"Already cached: {cached}")
    print(f"Remaining: {remaining}")
    print(f"Estimated time at 0.08s/call: {remaining * 0.08:.0f}s ({remaining * 0.08 / 60:.1f} min)")
    
    pairs_list = sorted(p for p in pairs if not os.path.exists(os.path.join(MF_DIR, f"{p[0]}_{p[1]}.json")))
    
    done = 0
    errors = 0
    t_start = time.time()
    
    for ts_code, trade_date in pairs_list:
        cache_file = os.path.join(MF_DIR, f"{ts_code}_{trade_date}.json")
        
        try:
            df_mf = pro.moneyflow(ts_code=ts_code, trade_date=trade_date)
            if df_mf is not None and len(df_mf) > 0:
                row = df_mf.iloc[0].to_dict()
                with open(cache_file, "w") as fp:
                    json.dump(row, fp, default=str)
            else:
                with open(cache_file, "w") as fp:
                    json.dump(None, fp)
        except Exception as e:
            msg = str(e)
            if "过快" in msg or "频率" in msg:
                time.sleep(2.0)
                try:
                    df_mf = pro.moneyflow(ts_code=ts_code, trade_date=trade_date)
                    if df_mf is not None and len(df_mf) > 0:
                        row = df_mf.iloc[0].to_dict()
                        with open(cache_file, "w") as fp:
                            json.dump(row, fp, default=str)
                    else:
                        with open(cache_file, "w") as fp:
                            json.dump(None, fp)
                except:
                    errors += 1
            else:
                errors += 1
        
        done += 1
        time.sleep(0.08)
        
        if done % 200 == 0:
            elapsed = time.time() - t_start
            rate = done / elapsed if elapsed > 0 else 0
            eta = (remaining - done) / rate if rate > 0 else 0
            print(f"  [{done}/{len(pairs_list)}] errors={errors} rate={rate:.1f}/s ETA={eta/60:.0f}min")
    
    elapsed = time.time() - t_start
    print(f"\nDone! {done} fetched, {errors} errors, {elapsed/60:.1f} min")
    print(f"Cached total now: {len([f for f in os.listdir(MF_DIR) if f.endswith('.json')])}")

if __name__ == "__main__":
    main()
