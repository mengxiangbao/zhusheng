# -*- coding: utf-8 -*-
"""核心分析模块 - 涨停/大涨股票大单分析"""
import sys
import time
import pandas as pd
import numpy as np
from config import get_pro
from fetch_data import (
    get_trade_cal, get_stock_list, get_daily_batch,
    get_moneyflow, get_moneyflow_batch, get_index_daily, get_stk_mins
)

pro = get_pro()

def find_surge_stocks(daily_df, threshold=8.0):
    """从日线数据中筛选涨幅>=threshold%的股票"""
    surge = daily_df[daily_df["pct_chg"] >= threshold].copy()
    surge = surge.sort_values(["trade_date", "pct_chg"], ascending=[False, False])
    surge["trade_date"] = surge["trade_date"].astype(str)
    print(f"涨幅>={threshold}%的记录数: {len(surge)}")
    return surge

def build_analysis_dataset(surge_df, lookback_days=5):
    """
    对每笔大涨记录，收集：
    - 大涨当日及前 lookback_days 天的资金流向（大单）数据
    - 大涨当日的集合竞价数据
    """
    # 获取所有需要查询的 (ts_code, trade_date) 组合
    all_dates = sorted(surge_df["trade_date"].unique())
    
    # 建立日期索引（往前推N天）
    date_to_prev = {}
    for i, d in enumerate(all_dates):
        date_to_prev[d] = all_dates[i+1:i+1+lookback_days]
    
    # 收集所有需要查询的记录
    query_records = []
    surge_records = []
    for _, row in surge_df.iterrows():
        ts_code = row["ts_code"]
        surge_date = row["trade_date"]
        surge_records.append(row)
        # 大涨日
        query_records.append((ts_code, surge_date))
        # 前N天
        prev_dates = date_to_prev.get(surge_date, [])
        for pd_ in prev_dates:
            query_records.append((ts_code, pd_))
    
    print(f"需要查询资金流向记录数: {len(query_records)}")
    print(f"涉及大涨事件数: {len(surge_records)}")
    
    # 去重
    unique_records = list(set(query_records))
    print(f"去重后: {len(unique_records)}")
    
    # 批量获取资金流向
    print("开始获取资金流向数据...")
    mf_df = get_moneyflow_batch(unique_records, delay=0.12)
    
    if mf_df.empty:
        print("[!] 未获取到资金流向数据")
        return pd.DataFrame(), pd.DataFrame()
    
    # 整理数据
    mf_df["trade_date"] = mf_df["trade_date"].astype(str)
    
    # 获取指数数据用于计算占比
    print("获取指数成交额数据...")
    min_date = min(mf_df["trade_date"].unique())
    max_date = max(mf_df["trade_date"].unique())
    
    sh_df = get_index_daily("000001.SH", min_date, max_date)
    sz_df = get_index_daily("399001.SZ", min_date, max_date)
    
    # 合并两市成交额
    if not sh_df.empty and not sz_df.empty:
        sh_df["trade_date"] = sh_df["trade_date"].astype(str)
        sz_df["trade_date"] = sz_df["trade_date"].astype(str)
        market_amount = pd.merge(
            sh_df[["trade_date", "amount"]].rename(columns={"amount": "sh_amount"}),
            sz_df[["trade_date", "amount"]].rename(columns={"amount": "sz_amount"}),
            on="trade_date", how="inner"
        )
        market_amount["total_amount"] = market_amount["sh_amount"] + market_amount["sz_amount"]
        print(f"指数数据: {len(market_amount)} 个交易日")
    else:
        market_amount = pd.DataFrame()
    
    # 构建分析数据集
    analysis_rows = []
    for _, surge_row in surge_df.iterrows():
        ts_code = surge_row["ts_code"]
        surge_date = str(surge_row["trade_date"])
        
        # 大涨日的大单数据
        surge_mf = mf_df[(mf_df["ts_code"] == ts_code) & (mf_df["trade_date"] == surge_date)]
        
        if surge_mf.empty:
            continue
        
        surge_mf_row = surge_mf.iloc[0]
        
        # 计算大单净额 (大单+特大单买入 - 大单+特大单卖出)
        big_buy = (surge_mf_row.get("buy_lg_amount", 0) or 0) + (surge_mf_row.get("buy_elg_amount", 0) or 0)
        big_sell = (surge_mf_row.get("sell_lg_amount", 0) or 0) + (surge_mf_row.get("sell_elg_amount", 0) or 0)
        big_net = big_buy - big_sell
        
        # 获取前N天的大单净额
        prev_net = []
        prev_dates_list = date_to_prev.get(surge_date, [])
        for pd_ in prev_dates_list:
            prev_mf = mf_df[(mf_df["ts_code"] == ts_code) & (mf_df["trade_date"] == pd_)]
            if not prev_mf.empty:
                p_row = prev_mf.iloc[0]
                p_buy = (p_row.get("buy_lg_amount", 0) or 0) + (p_row.get("buy_elg_amount", 0) or 0)
                p_sell = (p_row.get("sell_lg_amount", 0) or 0) + (p_row.get("sell_elg_amount", 0) or 0)
                prev_net.append({
                    "date": pd_,
                    "big_net": p_buy - p_sell,
                    "big_buy": p_buy,
                    "big_sell": p_sell
                })
        
        # 当日成交额占比
        stock_amount = surge_row.get("amount", 0) or 0
        market_row = market_amount[market_amount["trade_date"] == surge_date]
        market_total = market_row.iloc[0]["total_amount"] if not market_row.empty else None
        amount_ratio = (stock_amount / market_total * 100) if market_total and market_total > 0 else None
        
        # 大单净额占个股成交额比例
        big_net_ratio = (big_net / stock_amount * 100) if stock_amount > 0 else None
        
        record = {
            "ts_code": ts_code,
            "name": surge_row.get("name", ""),
            "surge_date": surge_date,
            "pct_chg": surge_row["pct_chg"],
            "close": surge_row.get("close"),
            "open": surge_row.get("open"),
            "vol": surge_row.get("vol"),
            "amount": stock_amount,
            "market_total_amount": market_total,
            "amount_ratio_pct": amount_ratio,
            "big_buy": big_buy,
            "big_sell": big_sell,
            "big_net": big_net,
            "big_net_ratio_pct": big_net_ratio,
            "prev_big_net": prev_net,
            "prev_avg_net": np.mean([p["big_net"] for p in prev_net]) if prev_net else None,
            "prev_net_trend": [p["big_net"] for p in prev_net],
        }
        analysis_rows.append(record)
    
    df_result = pd.DataFrame(analysis_rows)
    print(f"分析数据集构建完成: {len(df_result)} 条有效记录")
    return df_result, market_amount

def analyze_auction(surge_df, sample_size=20):
    """分析大涨股票当日的集合竞价数据（采样分析）"""
    print(f"\n=== 集合竞价分析 (采样 {min(sample_size, len(surge_df))} 只) ===")
    sample = surge_df.head(sample_size)
    
    auction_results = []
    for _, row in sample.iterrows():
        ts_code = row["ts_code"]
        trade_date = str(row["trade_date"])
        
        df_mins = get_stk_mins(ts_code, trade_date, freq="1min")
        if df_mins is None or df_mins.empty:
            continue
        
        # 筛选集合竞价时段 (9:15 - 9:25)
        df_mins["trade_time"] = pd.to_datetime(df_mins["trade_time"])
        auction = df_mins[
            (df_mins["trade_time"].dt.hour == 9) &
            (df_mins["trade_time"].dt.minute >= 15) &
            (df_mins["trade_time"].dt.minute <= 25)
        ]
        
        if auction.empty:
            continue
        
        auction_vol = auction["vol"].sum()
        auction_amount = auction["amount"].sum()
        
        auction_results.append({
            "ts_code": ts_code,
            "trade_date": trade_date,
            "auction_vol": auction_vol,
            "auction_amount": auction_amount,
            "auction_count": len(auction)
        })
        time.sleep(0.15)
    
    df_auction = pd.DataFrame(auction_results)
    if not df_auction.empty:
        print(f"集合竞价数据: {len(df_auction)} 条")
        print(df_auction.describe())
    return df_auction

def generate_statistics(df_analysis):
    """生成统计摘要"""
    if df_analysis.empty:
        return
    
    print("\n" + "=" * 60)
    print(" 大涨股票大单分析统计摘要")
    print("=" * 60)
    
    print(f"\n总样本数: {len(df_analysis)}")
    print(f"平均涨幅: {df_analysis['pct_chg'].mean():.2f}%")
    print(f"最大涨幅: {df_analysis['pct_chg'].max():.2f}%")
    
    # 大单净额统计
    big_net = df_analysis["big_net"].dropna()
    print(f"\n--- 大涨当日大单净额 (万元) ---")
    print(f"  均值: {big_net.mean():.0f}")
    print(f"  中位数: {big_net.median():.0f}")
    print(f"  正值占比: {(big_net > 0).mean()*100:.1f}%")
    print(f"  负值占比: {(big_net < 0).mean()*100:.1f}%")
    
    # 大单净额占比
    big_net_ratio = df_analysis["big_net_ratio_pct"].dropna()
    print(f"\n--- 大涨当日大单净额占个股成交额比例(%) ---")
    print(f"  均值: {big_net_ratio.mean():.2f}%")
    print(f"  中位数: {big_net_ratio.median():.2f}%")
    
    # 个股成交额占两市比例
    amount_ratio = df_analysis["amount_ratio_pct"].dropna()
    print(f"\n--- 大涨当日个股成交额占两市比例(%) ---")
    print(f"  均值: {amount_ratio.mean():.4f}%")
    print(f"  中位数: {amount_ratio.median():.4f}%")
    
    # 爆发前大单趋势分析
    print(f"\n--- 爆发前大单净额趋势 ---")
    prev_nets = df_analysis["prev_avg_net"].dropna()
    if len(prev_nets) > 0:
        print(f"  前N天平均大单净额均值: {prev_nets.mean():.0f}")
        print(f"  前N天大单净额正值占比: {(prev_nets > 0).mean()*100:.1f}%")
    
    # 按涨幅区间分组
    df_analysis["pct_bucket"] = pd.cut(df_analysis["pct_chg"], bins=[8, 9, 9.5, 10, 100], 
                                         labels=["8%-9%", "9%-9.5%", "9.5%-10%", "涨停(>=10%)"])
    print(f"\n--- 按涨幅区间分组统计 ---")
    for bucket, group in df_analysis.groupby("pct_bucket", observed=False):
        if len(group) > 0:
            print(f"  {bucket}: {len(group)} 只, 平均大单净额 {group['big_net'].mean():.0f}万元, "
                  f"大单净额占比均值 {group['big_net_ratio_pct'].mean():.2f}%")

def export_results(df_analysis, df_auction=None):
    """导出分析结果到 Excel"""
    output_file = "D:/量化/zhusheng/surge_analysis_result.xlsx"
    
    with pd.ExcelWriter(output_file, engine="openpyxl") as writer:
        # 主分析表
        export_cols = [c for c in df_analysis.columns if c not in ["prev_big_net", "prev_net_trend"]]
        df_analysis[export_cols].to_excel(writer, sheet_name="大涨分析汇总", index=False)
        
        # 前N天大单详情（展开）
        prev_detail = []
        for _, row in df_analysis.iterrows():
            for p in (row.get("prev_big_net") or []):
                prev_detail.append({
                    "ts_code": row["ts_code"],
                    "surge_date": row["surge_date"],
                    "prev_date": p["date"],
                    "big_net": p["big_net"],
                    "big_buy": p["big_buy"],
                    "big_sell": p["big_sell"],
                })
        if prev_detail:
            pd.DataFrame(prev_detail).to_excel(writer, sheet_name="前N天大单详情", index=False)
        
        if df_auction is not None and not df_auction.empty:
            df_auction.to_excel(writer, sheet_name="集合竞价分析", index=False)
    
    print(f"\n[OK] 结果已导出: {output_file}")
    return output_file
