# -*- coding: utf-8 -*-
"""集合竞价分析 - stk_auction 小批量+重试版"""
import sys, io, os, time, json
import pandas as pd, numpy as np
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
from config import get_pro; pro = get_pro()

DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DAILY_DIR = os.path.join(DATA, "daily"); MF_DIR = os.path.join(DATA, "moneyflow")
AUC_DIR = os.path.join(DATA, "auction"); os.makedirs(AUC_DIR, exist_ok=True)

def load_surge(threshold=8.0):
    all_s = []
    for f in sorted(os.listdir(DAILY_DIR)):
        if not f.endswith('.csv'): continue
        df = pd.read_csv(os.path.join(DAILY_DIR, f), dtype={"ts_code": str})
        mask = df["ts_code"].str.match(r"^(60|00)\d{4}\.(SH|SZ)$")
        s = df[mask & (df["pct_chg"] >= threshold)]
        if len(s) > 0: all_s.append(s)
    return pd.concat(all_s, ignore_index=True).sort_values(["trade_date", "pct_chg"], ascending=[False, False]) if all_s else pd.DataFrame()

def load_mf():
    recs = []
    for f in os.listdir(MF_DIR):
        if not f.endswith('.json'): continue
        with open(os.path.join(MF_DIR, f), "r") as fp:
            r = json.load(fp)
        if r: recs.append(r)
    df = pd.DataFrame(recs) if recs else pd.DataFrame()
    if not df.empty: df["trade_date"] = df["trade_date"].astype(str)
    return df

def fetch_one_auction(ts_code, trade_date):
    """单个 stk_auction 调用，带重试"""
    for attempt in range(3):
        try:
            df = pro.stk_auction(ts_code=ts_code, trade_date=str(trade_date))
            return df
        except Exception as e:
            if attempt < 2:
                time.sleep(2 * (attempt + 1))
    return None

def fetch_auction_events(surge_df, mf_df, max_events=200):
    print("[Step 1] 逐条获取集合竞价数据 (小批量)...")
    if not mf_df.empty:
        mf_keys = set(zip(mf_df["ts_code"].astype(str), mf_df["trade_date"].astype(str)))
        surge_df = surge_df.copy()
        surge_df["key"] = surge_df.apply(lambda r: (str(r["ts_code"]), str(r["trade_date"])), axis=1)
        working = surge_df[surge_df["key"].isin(mf_keys)].head(max_events)
    else:
        working = surge_df.head(max_events)

    print(f"  处理 {len(working)} 条大涨事件")
    results = []; new_f = 0; cache_h = 0; errors = 0
    t0 = time.time()

    # Group by trade_date for batch query efficiency
    date_groups = {}
    for _, r in working.iterrows():
        td = str(r["trade_date"])
        if td not in date_groups:
            date_groups[td] = []
        date_groups[td].append(r)

    dates = sorted(date_groups.keys(), reverse=True)
    total_events = len(working)

    for di, td in enumerate(dates):
        events = date_groups[td]
        codes = [str(e["ts_code"]) for e in events]

        # Check date-level cache
        cf = os.path.join(AUC_DIR, f"auc_{td}.json")
        if os.path.exists(cf):
            with open(cf, "r") as f:
                cached = json.load(f)
            if cached:
                for item in cached:
                    if item.get("ts_code") in codes:
                        results.append(item)
                        cache_h += 1
                continue

        # Fetch in small batches of 3
        day_results = []
        for j in range(0, len(codes), 3):
            batch = codes[j:j+3]
            cs = ",".join(batch)
            try:
                df_auc = pro.stk_auction(ts_code=cs, trade_date=td)
                if df_auc is not None and len(df_auc) > 0:
                    day_results.extend(df_auc.to_dict("records"))
                time.sleep(0.8)
            except Exception as e:
                # Retry one-by-one
                for c in batch:
                    try:
                        time.sleep(1.5)
                        df_auc = pro.stk_auction(ts_code=c, trade_date=td)
                        if df_auc is not None and len(df_auc) > 0:
                            day_results.extend(df_auc.to_dict("records"))
                    except:
                        errors += 1

        if day_results:
            # Merge with surge info
            day_codes_set = {r["ts_code"] for r in day_results}
            for e in events:
                ts = str(e["ts_code"])
                if ts in day_codes_set:
                    for dr in day_results:
                        if dr.get("ts_code") == ts:
                            dr["pct_chg"] = float(e["pct_chg"])
                            dr["name"] = e.get("name", "")
                            dr["daily_close"] = float(e.get("close", 0) or 0)
                            dr["daily_vol"] = float(e.get("vol", 0) or 0)
                            dr["daily_amount"] = float(e.get("amount", 0) or 0)
                            dr["daily_pre_close"] = float(e.get("pre_close", 0) or 0)
            results.extend(day_results)
            new_f += len(day_results)
            with open(cf, "w") as f:
                json.dump(day_results, f, default=str)

        elapsed = time.time() - t0
        done_events = new_f + cache_h
        if (di+1) % 10 == 0:
            rate = done_events / elapsed if elapsed > 0 else 0
            eta = (total_events - done_events) / rate if rate > 0 else 0
            print(f"  [{di+1}/{len(dates)}天] {done_events}/{total_events}条 ETA={eta/60:.0f}min")

    df = pd.DataFrame(results) if results else pd.DataFrame()
    print(f"  完成: {len(df)}条 | {time.time()-t0:.0f}s")
    return df

def analyze(df_auc, mf_df):
    print("\n[Step 2] 定量分析...")
    if df_auc.empty: print("  无数据"); return df_auc
    n = len(df_auc)

    df_auc["auc_amt"] = df_auc["amount"].astype(float)
    df_auc["auc_vol"] = df_auc["vol"].astype(float)
    df_auc["auc_price"] = df_auc["price"].astype(float)
    df_auc["pre_c"] = df_auc["pre_close"].astype(float)
    df_auc["d_amt"] = df_auc["daily_amount"].astype(float) * 1000  # daily amount in 千元, convert to 元
    df_auc["d_vol"] = df_auc["daily_vol"].astype(float)
    df_auc["to_r"] = df_auc["turnover_rate"].astype(float)
    df_auc["vol_r"] = df_auc["volume_ratio"].astype(float)

    df_auc["gap_pct"] = (df_auc["auc_price"] / df_auc["pre_c"] - 1) * 100
    df_auc["auc_amt_r"] = df_auc["auc_amt"] / df_auc["d_amt"] * 100
    df_auc["auc_vol_r"] = df_auc["auc_vol"] / df_auc["d_vol"] * 100

    print(f"  样本数: {n}  平均涨幅: {df_auc['pct_chg'].mean():.2f}%")

    g = df_auc["gap_pct"]
    print(f"\n  === 竞价跳空幅度 ===")
    print(f"  均值: {g.mean():.2f}%  中位数: {g.median():.2f}%")
    print(f"  高开: {(g>0).mean()*100:.1f}%  高开>2%: {(g>2).mean()*100:.1f}%  低开: {(g<0).mean()*100:.1f}%")

    ar = df_auc["auc_amt_r"]
    print(f"\n  === 竞价成交额占全日比例 ===")
    print(f"  均值: {ar.mean():.2f}%  中位数: {ar.median():.2f}%")
    for lo,hi,lb in [(0,1,'<1%'),(1,2,'1-2%'),(2,3,'2-3%'),(3,5,'3-5%'),(5,100,'>5%')]:
        c=((ar>=lo)&(ar<hi)if hi<100 else(ar>=lo)).sum()
        if c>0: print(f"    {lb}: {c} ({c/n*100:.1f}%)")

    to = df_auc["to_r"]
    print(f"\n  === 竞价换手率 ===")
    print(f"  均值: {to.mean():.4f}%  中位数: {to.median():.4f}%")

    volr = df_auc["vol_r"]
    print(f"\n  === 竞价量比 ===")
    print(f"  均值: {volr.mean():.2f}  中位数: {volr.median():.2f}")
    print(f"  >1:{(volr>1).mean()*100:.1f}%  >2:{(volr>2).mean()*100:.1f}%")

    aa = df_auc["auc_amt"] / 10000
    print(f"\n  === 竞价成交额(万元) ===")
    print(f"  均值: {aa.mean():.0f}万  中位数: {aa.median():.0f}万")

    if not mf_df.empty:
        mf_df = mf_df.copy(); mf_df["trade_date"] = mf_df["trade_date"].astype(str)
        df_auc["trade_date"] = df_auc["trade_date"].astype(str)
        mg = df_auc.merge(mf_df[["ts_code","trade_date","buy_lg_amount","buy_elg_amount","sell_lg_amount","sell_elg_amount"]], on=["ts_code","trade_date"], how="left")
        mg["big_net"] = (mg["buy_lg_amount"].fillna(0).astype(float)+mg["buy_elg_amount"].fillna(0).astype(float)-mg["sell_lg_amount"].fillna(0).astype(float)-mg["sell_elg_amount"].fillna(0).astype(float))
        hm = mg.dropna(subset=["big_net"])

        print(f"\n  === 竞价+大单关联 ({len(hm)}条) ===")
        if len(hm) > 0:
            hm["gap_b"] = pd.cut(hm["gap_pct"].fillna(0), bins=[-100,0,0.5,1,2,5,100], labels=["低开","<0.5%","0.5-1%","1-2%","2-5%",">5%"])
            print("  按跳空幅度的大单净额:")
            for b,g2 in hm.groupby("gap_b", observed=False):
                if len(g2): print(f"    {b}: {len(g2)}只, 大单净额{g2['big_net'].mean():.0f}万, 净流入{(g2['big_net']>0).mean()*100:.1f}%")

            hm["amt_b"] = pd.cut(hm["auc_amt_r"], bins=[0,1,2,3,5,100], labels=["<1%","1-2%","2-3%","3-5%",">5%"])
            print("  按竞价额占比的大单净额:")
            for b,g2 in hm.groupby("amt_b", observed=False):
                if len(g2): print(f"    {b}: {len(g2)}只, 大单净额{g2['big_net'].mean():.0f}万")

            print("  相关系数:")
            for col,lb in [("gap_pct","跳空"),("auc_amt_r","额占比"),("to_r","换手率"),("vol_r","量比")]:
                c = hm[col].corr(hm["big_net"])
                print(f"    {lb} vs 大单净额: {c:.3f}")

    df_auc["pb"] = pd.cut(df_auc["pct_chg"], bins=[8,9,9.5,10,100], labels=["8%-9%","9%-9.5%","9.5%-10%","涨停>=10%"])
    print("\n  === 按涨幅分组 ===")
    for b,g2 in df_auc.groupby("pb", observed=False):
        if len(g2): print(f"  {b}: {len(g2)}只, 跳空{g2['gap_pct'].mean():.2f}%, 额占比{g2['auc_amt_r'].mean():.2f}%, 换手率{g2['to_r'].mean():.4f}%, 量比{g2['vol_r'].mean():.2f}")

    return df_auc

def summary(df):
    print("\n"+"="*60+"\n  集合竞价规律总结\n"+"="*60)
    if df.empty: return
    n=len(df)
    print(f"\n1. 竞价跳空: {(df['gap_pct']>0).mean()*100:.1f}%高开, 均值{df['gap_pct'].mean():.2f}% -> 集合竞价已出现明显买盘推升")
    print(f"2. 竞价放量: 额占比均值{df['auc_amt_r'].mean():.2f}%, 量比均值{df['vol_r'].mean():.2f} -> 集合竞价阶段已显著放量")
    print(f"3. 竞价换手率: {df['to_r'].mean():.4f}% -> 竞价换手越高, 当日爆发力越强")
    both = df[(df['gap_pct']>1)&(df['auc_amt_r']>df['auc_amt_r'].median())]
    print(f"4. 高开>1%+竞价放量(超中位数): {len(both)}/{n}({len(both)/max(n,1)*100:.1f}%) -> 最强竞价信号组合")

def export(df):
    if df.empty: return
    out = os.path.join(DATA, "..", "auction_analysis_result.xlsx")
    df.to_excel(out, sheet_name="集合竞价分析", index=False, engine="openpyxl")
    print(f"\n[OK] {out}")

def main():
    print("="*60+"\n  集合竞价分析 (stk_auction 小批量)\n"+"="*60)
    sdf = load_surge(); mf = load_mf()
    print(f"  大涨: {len(sdf)}次, 资金流向: {len(mf)}条")
    df = fetch_auction_events(sdf, mf, max_events=200)
    if df.empty: print("[!] 无数据"); return
    analyze(df, mf); summary(df); export(df)
    print("\nDone!")

if __name__ == "__main__": main()



