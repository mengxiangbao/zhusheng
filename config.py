# -*- coding: utf-8 -*-
"""Tushare API 配置"""
import tushare as ts

TOKEN = "jdctbPvOhBhOcaPDhFHKTKqYBFEDbsjChkktZdMvMjXVvUtofqhsxyvMebDQMXak"
API_URL = "http://101.35.233.113:8020/"

def get_pro():
    """获取配置好的 Tushare Pro API 实例"""
    pro = ts.pro_api(TOKEN)
    pro._DataApi__http_url = API_URL
    return pro
