# -*- coding: utf-8 -*-
"""
沪深主板大涨股票大单分析 - 主分析流程
(依赖已缓存的日线和资金流向数据)
"""
import sys, io, os, time, json
import pandas as pd
import numpy as np
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from config import get_pro
pro = get_pro()

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
DAILY_DIR = os.path.join(DATA_DIR, "daily")
MF_DIR = os.path.join(DATA_DIR, "moneyflow")

# ============================================================
def load_surge_events(threshold=8.0):
    """从缓存日线中加载大涨事件"""
    print("[Step 1] 加载大涨事件...")
    
    all_surge = []
    files = [f for f in os.listdir(DAILY_DIR) if f.endswith('.csv')]
    for f in sorted(files):
        df = pd.read_csv(os.path.join(DAILY_DIR, f), dtype={"ts_code": str})
        mask = df["ts_code"].str.match(r"^(60|00)\d{4}\.(SH|SZ)$")
        surge = df[mask & (df["pct_chg"] >= threshold)]
        if len(surge) > 0:
            all_surge.append(surge)
    
    if all_surge:
        surge_df = pd.concat(all_surge, ignore_index=True)
        surge_df = surge_df.sort_values(["trade_date", "pct_chg"], ascending=[False, False])
    else:
        surge_df = pd.DataFrame()
    
    print(f"  大涨事件: {len(surge_df)} 次, {surge_df['ts_code'].nunique() if not surge_df.empty else 0} 只股票")
    
    # Load stock names
    stock_list = pd.read_csv(os.path.join(DATA_DIR, "stock_list.csv"), dtype=str)
    if "name" not in surge_df.columns:
        surge_df = surge_df.merge(stock_list[["ts_code", "name"]], on="ts_code", how="left")
    
    return surge_df

def load_moneyflow():
    """加载已缓存的资金流向数据"""
    print("[Step 2] 加载资金流向缓存...")
    records = []
    mf_files = [f for f in os.listdir(MF_DIR) if f.endswith('.json')]
    for f in mf_files:
        with open(os.path.join(MF_DIR, f), "r") as fp:
            row = json.load(fp)
        if row:
            records.append(row)
    df = pd.DataFrame(records) if records else pd.DataFrame()
    print(f"  资金流向记录: {len(df)} 条")
    if not df.empty:
        df["trade_date"] = df["trade_date"].astype(str)
    return df

def load_index_data():
    """加载或获取指数成交额"""
    print("[Step 3] 获取沪深两市成交额...")
    cache_file = os.path.join(DATA_DIR, "index_amount.csv")
    if os.path.exists(cache_file):
        df = pd.read_csv(cache_file, dtype=str)
        print(f"  指数数据(缓存): {len(df)} 天")
        return df
    
    # Fetch
    cal = pd.read_csv(os.path.join(DATA_DIR, "trade_cal.csv"), dtype=str)
    trade_dates = cal["cal_date"].tolist()[:120]
    min_date = trade_dates[-1]
    max_date = trade_dates[0]
    
    try:
        sh = pro.index_daily(ts_code="000001.SH", start_date=min_date, end_date=max_date)
        time.sleep(0.5)
        sz = pro.index_daily(ts_code="399001.SZ", start_date=min_date, end_date=max_date)
        if sh is not None and sz is not None:
            sh["trade_date"] = sh["trade_date"].astype(str)
            sz["trade_date"] = sz["trade_date"].astype(str)
            merged = pd.merge(
                sh[["trade_date", "amount"]].rename(columns={"amount": "sh_amount"}),
                sz[["trade_date", "amount"]].rename(columns={"amount": "sz_amount"}),
                on="trade_date", how="inner"
            )
            merged["total_amount"] = merged["sh_amount"].astype(float) + merged["sz_amount"].astype(float)
            merged.to_csv(cache_file, index=False)
            print(f"  指数数据(新): {len(merged)} 天")
            return merged
    except Exception as e:
        print(f"  [!] 获取失败: {e}")
    return pd.DataFrame()

# ============================================================
def analyze(surge_df, mf_df, market_df, lookback=5):
    print("[Step 4] 核心定量分析...")
    
    if surge_df.empty or mf_df.empty:
        print("  数据不足，跳过")
        return pd.DataFrame()
    
    # Load dates for lookback
    cal = pd.read_csv(os.path.join(DATA_DIR, "trade_cal.csv"), dtype=str)
    trade_dates = cal["cal_date"].tolist()[:150]
    date_index = {d: i for i, d in enumerate(trade_dates)}
    
    rows = []
    matched = 0
    for _, sr in surge_df.iterrows():
        ts_code = str(sr["ts_code"])
        surge_date = str(sr["trade_date"])
        
        smf = mf_df[(mf_df["ts_code"] == ts_code) & (mf_df["trade_date"] == surge_date)]
        if smf.empty:
            continue
        matched += 1
        sm = smf.iloc[0]
        
        big_buy = (float(sm.get("buy_lg_amount", 0) or 0) + float(sm.get("buy_elg_amount", 0) or 0))
        big_sell = (float(sm.get("sell_lg_amount", 0) or 0) + float(sm.get("sell_elg_amount", 0) or 0))
        big_net = big_buy - big_sell
        
        stock_amount = float(sr.get("amount", 0) or 0)
        
        prev_nets = []
        idx = date_index.get(surge_date, -1)
        for j in range(1, lookback + 1):
            if idx + j < len(trade_dates):
                pd_ = trade_dates[idx + j]
                pmf = mf_df[(mf_df["ts_code"] == ts_code) & (mf_df["trade_date"] == pd_)]
                if not pmf.empty:
                    pm = pmf.iloc[0]
                    p_buy = (float(pm.get("buy_lg_amount", 0) or 0) + float(pm.get("buy_elg_amount", 0) or 0))
                    p_sell = (float(pm.get("sell_lg_amount", 0) or 0) + float(pm.get("sell_elg_amount", 0) or 0))
                    prev_nets.append({"date": pd_, "big_net": p_buy - p_sell})
        
        market_total = None
        if not market_df.empty:
            mr = market_df[market_df["trade_date"] == surge_date]
            if not mr.empty:
                market_total = float(mr.iloc[0]["total_amount"])
        
        rows.append({
            "ts_code": ts_code,
            "name": sr.get("name", ""),
            "surge_date": surge_date,
            "pct_chg": float(sr["pct_chg"]),
            "close": float(sr.get("close", 0) or 0),
            "open": float(sr.get("open", 0) or 0),
            "vol": float(sr.get("vol", 0) or 0),
            "amount": stock_amount,
            "market_total": market_total,
            "amount_ratio_pct": round(stock_amount / market_total * 100, 6) if market_total else None,
            "big_buy": big_buy,
            "big_sell": big_sell,
            "big_net": big_net,
            "big_net_ratio_pct": round(big_net / stock_amount * 100, 2) if stock_amount > 0 else None,
            "prev_nets": prev_nets,
            "prev_avg_net": round(np.mean([p["big_net"] for p in prev_nets]), 2) if prev_nets else None,
            "prev_days_count": len(prev_nets),
        })
    
    df = pd.DataFrame(rows)
    print(f"  匹配到大单数据的大涨事件: {matched}/{len(surge_df)}")
    print(f"  分析记录: {len(df)} 条")
    return df

def report(df):
    print("\n" + "=" * 60)
    print("  定量统计摘要")
    print("=" * 60)
    
    if df.empty:
        print("  无数据")
        return
    
    n = len(df)
    print(f"\n样本数: {n}")
    print(f"平均涨幅: {df['pct_chg'].mean():.2f}%  最大涨幅: {df['pct_chg'].max():.2f}%")
    
    bn = df["big_net"].dropna()
    print(f"\n--- 大涨当日大单净额(万元) ---")
    print(f"  均值: {bn.mean():.0f}  中位数: {bn.median():.0f}")
    print(f"  正值占比: {(bn > 0).mean()*100:.1f}%  负值: {(bn < 0).mean()*100:.1f}%")
    print(f"  最大净买入: {bn.max():.0f}  最大净卖出: {bn.min():.0f}")
    
    bnr = df["big_net_ratio_pct"].dropna()
    print(f"\n--- 大单净额占个股成交比例(%) ---")
    print(f"  均值: {bnr.mean():.2f}%  中位数: {bnr.median():.2f}%")
    print(f"  >5%: {(bnr>5).mean()*100:.1f}%  >10%: {(bnr>10).mean()*100:.1f}%  >20%: {(bnr>20).mean()*100:.1f}%")
    
    pa = df["prev_avg_net"].dropna()
    if len(pa) > 0:
        print(f"\n--- 爆发前5天大单净额均值 ---")
        print(f"  均值: {pa.mean():.0f}万  正值占比: {(pa>0).mean()*100:.1f}%")
        both = df[(df["prev_avg_net"] > 0) & (df["big_net"] > 0)]
        print(f"  前5天+当天均净流入: {len(both)}/{n} ({len(both)/max(n,1)*100:.1f}%)")
        # Conditional probability: P(surge big_net>0 | prev_avg_net>0)
        prev_pos = df[df["prev_avg_net"] > 0]
        if len(prev_pos):
            surge_pos_given_prev = (prev_pos["big_net"] > 0).mean() * 100
            print(f"  前5天净流入条件下,当天大单净流入概率: {surge_pos_given_prev:.1f}%")
    
    ar = df["amount_ratio_pct"].dropna()
    if len(ar) > 0:
        print(f"\n--- 个股成交额占两市比例(%) ---")
        print(f"  均值: {ar.mean():.4f}%  中位数: {ar.median():.4f}%")
    
    df["pct_bucket"] = pd.cut(df["pct_chg"], bins=[8,9,9.5,10,100], labels=["8%-9%","9%-9.5%","9.5%-10%","涨停(>=10%)"])
    print(f"\n--- 按涨幅分组 ---")
    for bucket, g in df.groupby("pct_bucket", observed=False):
        if len(g):
            print(f"  {bucket}: {len(g)}只, 大单净额均值{g['big_net'].mean():.0f}万, 净额占比{g['big_net_ratio_pct'].mean():.2f}%")

def export(df):
    if df.empty:
        return
    output = os.path.join(DATA_DIR, "..", "surge_analysis_result.xlsx")
    export_cols = [c for c in df.columns if c not in ["prev_nets"]]
    with pd.ExcelWriter(output, engine="openpyxl") as w:
        df[export_cols].to_excel(w, sheet_name="大涨分析汇总", index=False)
        prev_rows = []
        for _, row in df.iterrows():
            for p in (row.get("prev_nets") or []):
                prev_rows.append({
                    "ts_code": row["ts_code"], "surge_date": row["surge_date"],
                    "prev_date": p["date"], "big_net": p["big_net"]
                })
        if prev_rows:
            pd.DataFrame(prev_rows).to_excel(w, sheet_name="前N天大单详情", index=False)
    print(f"\n[OK] 报告: {output}")
    return output

def main():
    print("=" * 60)
    print("  大涨股票大单分析")
    print("=" * 60)
    
    surge_df = load_surge_events()
    mf_df = load_moneyflow()
    market_df = load_index_data()
    
    df = analyze(surge_df, mf_df, market_df)
    report(df)
    export(df)
    print("\nDone!")

if __name__ == "__main__":
    main()
