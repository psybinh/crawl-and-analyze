"""
Phát hiện đột biến doanh thu / lợi nhuận trong 1-2 quý gần nhất.

Tiêu chí đột biến:
  - QoQ (so quý liền trước): thay đổi > THRESHOLD_QOQ (mặc định 50%)
  - YoY (so cùng quý năm ngoái): thay đổi > THRESHOLD_YOY (mặc định 40%)
  Nếu cả hai đều bật cờ -> đột biến "mạnh"
"""

import glob
import os
import re
from datetime import datetime
import pandas as pd
import numpy as np

os.makedirs('data', exist_ok=True)
RUN_TS = datetime.now().strftime('%Y%m%d_%H%M%S')
OUTPUT_FILE = f'data/ck_dotbien_{RUN_TS}.csv'

# Tự tìm file crawl mới nhất trong data/
_crawl_files = sorted(glob.glob('data/ck_crawl_financials_*.csv'))
INPUT_FILE = _crawl_files[-1] if _crawl_files else 'data/ck_crawl_financials.csv'

THRESHOLD_QOQ = 0.20
THRESHOLD_YOY = 0.20
RECENT_N = 1           # kiểm tra 1 quý gần nhất


def parse_quarter(label: str):
    """'Quý 2/2025\\n...' -> (2025, 2) để sort được"""
    m = re.search(r'Quý\s*(\d)\s*/\s*(\d{4})', label)
    if m:
        q, y = int(m.group(1)), int(m.group(2))
        return y * 10 + q
    return 0


def clean_number(val):
    """Chuyển chuỗi số (có dấu phân cách) sang float"""
    if pd.isna(val) or str(val).strip() in ('N/A', '', '-', '--'):
        return np.nan
    s = str(val).replace(',', '').replace(' ', '').replace('\xa0', '')
    try:
        return float(s)
    except ValueError:
        return np.nan


def pct_change(new, old):
    """% thay đổi, trả về NaN nếu old = 0"""
    if pd.isna(new) or pd.isna(old) or old == 0:
        return np.nan
    return (new - old) / abs(old)


def analyze(df: pd.DataFrame, col: str, label: str):
    """Phân tích đột biến cho một cột chỉ tiêu"""
    rows = []
    for ma, grp in df.groupby('ma'):
        grp = grp.copy()
        grp['_sort'] = grp['quy'].apply(parse_quarter)
        grp = grp.sort_values('_sort').reset_index(drop=True)
        grp['_val'] = grp[col].apply(clean_number)

        n = len(grp)
        if n < 3:
            continue

        for i in range(max(0, n - RECENT_N), n):
            cur_val = grp.loc[i, '_val']
            cur_quy = grp.loc[i, 'quy'].split('\n')[0].strip()
            if pd.isna(cur_val):
                continue

            # QoQ
            qoq = np.nan
            if i >= 1:
                qoq = pct_change(cur_val, grp.loc[i - 1, '_val'])

            # YoY (quý i-4 nếu có)
            yoy = np.nan
            if i >= 4:
                yoy = pct_change(cur_val, grp.loc[i - 4, '_val'])

            flag_qoq = not pd.isna(qoq) and abs(qoq) >= THRESHOLD_QOQ
            flag_yoy = not pd.isna(yoy) and abs(yoy) >= THRESHOLD_YOY

            if flag_qoq or flag_yoy:
                strength = 'MẠNH' if (flag_qoq and flag_yoy) else ('QoQ' if flag_qoq else 'YoY')
                direction = 'TĂNG ▲' if cur_val > (grp.loc[i - 1, '_val'] if i >= 1 else cur_val) else 'GIẢM ▼'
                rows.append({
                    'ma': ma,
                    'quy': cur_quy,
                    'chi_tieu': label,
                    'gia_tri': f"{cur_val:,.0f}",
                    'qoq_%': f"{qoq*100:+.1f}%" if not pd.isna(qoq) else 'N/A',
                    'yoy_%': f"{yoy*100:+.1f}%" if not pd.isna(yoy) else 'N/A',
                    'dot_bien': strength,
                    'huong': direction,
                })

    return pd.DataFrame(rows)


def main():
    try:
        df = pd.read_csv(INPUT_FILE, sep='\t', dtype=str)
    except FileNotFoundError:
        print(f"[!] Không tìm thấy {INPUT_FILE}. Hãy chạy crawler trước.")
        return

    print(f"Đã load {len(df)} dòng, {df['ma'].nunique()} công ty\n")

    results = []
    for col, label in [
        ('doanh_thu', 'Doanh thu'),
        ('loi_nhuan_sau_thue', 'Lợi nhuận sau thuế'),
    ]:
        chunk = analyze(df, col, label)
        if not chunk.empty:
            results.append(chunk)

    if not results:
        print("Không phát hiện đột biến nào theo ngưỡng hiện tại.")
        return

    out = pd.concat(results, ignore_index=True)

    # Sort: đột biến mạnh lên đầu, rồi theo chỉ tiêu, rồi theo % QoQ
    strength_order = {'MẠNH': 0, 'QoQ': 1, 'YoY': 2}
    out['_order'] = out['dot_bien'].map(strength_order)
    out = out.sort_values(['_order', 'chi_tieu', 'ma']).drop(columns='_order')

    # --- In kết quả ---
    print("=" * 70)
    print(f"PHÁT HIỆN ĐỘT BIẾN ({RECENT_N} quý gần nhất)")
    print(f"Ngưỡng QoQ: ±{THRESHOLD_QOQ*100:.0f}%  |  YoY: ±{THRESHOLD_YOY*100:.0f}%")
    print("=" * 70)

    for strength in ['MẠNH', 'QoQ', 'YoY']:
        sub = out[out['dot_bien'] == strength]
        if sub.empty:
            continue
        tag = {'MẠNH': '⚡ ĐỘT BIẾN MẠNH (cả QoQ lẫn YoY)',
               'QoQ': '📊 Đột biến QoQ (so quý trước)',
               'YoY': '📅 Đột biến YoY (so cùng quý năm ngoái)'}[strength]
        print(f"\n{tag}")
        print("-" * 70)
        print(sub[['ma','quy','chi_tieu','gia_tri','qoq_%','yoy_%','huong']].to_string(index=False))

    out.drop(columns=[], errors='ignore').to_csv(
        OUTPUT_FILE, sep='\t', index=False, encoding='utf-8'
    )
    print(f"\n-> Kết quả lưu tại {OUTPUT_FILE} ({len(out)} dòng)")


if __name__ == '__main__':
    main()
