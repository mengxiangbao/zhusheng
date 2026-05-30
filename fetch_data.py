# -*- coding: utf-8 -*-
"""数据获取模块 - 获取沪深A股行情、资金流向、指数等数据"""
import time
import pandas as pd
from config import get_pro

pro = get_pro()

def get_trade_cal(start_date, end_date):
    """获取交易日历"""
    df = pro.trade_cal(exchange="SSE", start_date=start_date, end_date=end_date, is_open=1)
    return sorted(df["cal_date"].tolist(), reverse=True)

def get_stock_list():
    """获取沪深主板A股列表（剔除ST、退市等）"""
    fields = "ts_code,name,area,industry,list_date,market"
    df = pro.stock_basic(exchange="", list_status="L", fields=fields)
    # 筛选沪深主板（上证主板60xxxx，深证主板00xxxx）
    df_main = df[df["ts_code"].str.match(r"^(60|00)\d{4}\.(SH|SZ)$")]
    # 剔除ST
    df_main = df_main[~df_main["name"].str.contains("ST|退")]
    print(f"沪深主板A股数量: {len(df_main)}")
    return df_main

def get_daily_batch(ts_codes, start_date, end_date):
    """批量获取日线行情（分批调用，每批500只）"""
    all_data = []
    batch_size = 500
    for i in range(0, len(ts_codes), batch_size):
        batch = ts_codes[i:i+batch_size]
        codes_str = ",".join(batch)
        try:
            df = pro.daily(ts_code=codes_str, start_date=start_date, end_date=end_date)
            if df is not None and len(df) > 0:
                all_data.append(df)
            print(f"  批次 {i//batch_size+1}: 获取 {len(batch)} 只股票, 返回 {len(df) if df is not None else 0} 条")
        except Exception as e:
            print(f"  批次 {i//batch_size+1} 出错: {e}")
        time.sleep(0.2)
    if all_data:
        return pd.concat(all_data, ignore_index=True)
    return pd.DataFrame()

def get_moneyflow(ts_code, trade_date):
    """获取单只股票某日资金流向（大小单数据）"""
    try:
        df = pro.moneyflow(ts_code=ts_code, trade_date=trade_date)
        if df is not None and len(df) > 0:
            return df.iloc[0]
    except Exception as e:
        pass
    return None

def get_moneyflow_batch(records, delay=0.15):
    """
    批量获取资金流向数据
    records: [(ts_code, trade_date), ...]
    """
    results = []
    for i, (ts_code, trade_date) in enumerate(records):
        row = get_moneyflow(ts_code, trade_date)
        if row is not None:
            results.append(row)
        if (i + 1) % 50 == 0:
            print(f"  资金流向进度: {i+1}/{len(records)}")
        time.sleep(delay)
    if results:
        return pd.DataFrame(results)
    return pd.DataFrame()

def get_index_daily(index_code, start_date, end_date):
    """获取指数日线数据（如上证指数、深证成指）"""
    df = pro.index_daily(ts_code=index_code, start_date=start_date, end_date=end_date)
    return df

def get_stk_mins(ts_code, trade_date, freq="1min"):
    """获取分钟线数据（用于集合竞价分析）"""
    try:
        df = pro.stk_mins(ts_code=ts_code, freq=freq, trade_date=trade_date)
        return df
    except Exception as e:
        return None

