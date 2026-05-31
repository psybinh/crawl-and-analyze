import os
from datetime import datetime
import pandas as pd
from playwright.sync_api import sync_playwright

os.makedirs('data', exist_ok=True)
RUN_TS = datetime.now().strftime('%Y%m%d_%H%M%S')
OUTPUT_FILE = f'data/ck_crawl_financials_{RUN_TS}.csv'

ck_link_df = pd.read_csv('ckc_data.csv', sep='\t')

MAX_QUARTERS = 20

# Fallback keywords theo thứ tự ưu tiên (xử lý DN thường + ngân hàng + bảo hiểm)
INCOME_KEYWORDS = {
    'doanh_thu': [
        'Doanh thu thuần',
        'Doanh thu hoạt động',
        'Thu nhập lãi thuần',
        'Tổng doanh thu',
        'Doanh thu',
    ],
    'loi_nhuan_sau_thue': [
        'Tổng LNST',
        'Lợi nhuận sau thuế',
        'Lợi nhuận sau thuế TNDN',
        'Lợi nhuận thuần trong kỳ',
        'LNST của CĐ Ngân hàng mẹ',
    ],
}

BALANCE_KEYWORDS = {
    'tong_tai_san': [
        'Tổng tài sản',
        'TỔNG TÀI SẢN',
        'Tổng cộng tài sản',
        'TỔNG CỘNG TÀI SẢN',
    ],
    'von_chu_so_huu': [
        'Vốn và các quỹ',
        'Vốn chủ sở hữu',
        'VỐN CHỦ SỞ HỮU',
        'Tổng vốn chủ sở hữu',
        'TỔNG VỐN CHỦ SỞ HỮU',
    ],
}


def get_quarter_labels(page, table_id):
    """Trả về list nhãn quý từ thead của bảng (bỏ cột đầu)"""
    labels = []
    try:
        ths = page.locator(f"//table[@id='{table_id}']//thead//th")
        count = ths.count()
        for i in range(1, count):  # bỏ cột 0 (tên chỉ tiêu)
            labels.append(ths.nth(i).inner_text().strip())
    except Exception:
        pass
    return labels


def extract_from_table(page, table_id, keywords_dict):
    """Trích xuất dữ liệu từ bảng theo keyword, trả về {quarter: {key: value}}"""
    result = {}
    try:
        quarter_labels = get_quarter_labels(page, table_id)
        if not quarter_labels:
            return result

        rows = page.locator(f"//table[@id='{table_id}']//tbody//tr")
        r_count = rows.count()

        for metric_key, kw_list in keywords_dict.items():
            for i in range(r_count):
                row_text = rows.nth(i).inner_text()
                if not any(kw.lower() in row_text.lower() for kw in kw_list):
                    continue

                # Dòng khớp - đọc từng ô giá trị (j=0 là tên chỉ tiêu, bỏ qua)
                cells = rows.nth(i).locator("td")
                c_count = cells.count()
                for j in range(1, c_count):
                    if j - 1 < len(quarter_labels):
                        q = quarter_labels[j - 1]
                        val = cells.nth(j).inner_text().strip()
                        result.setdefault(q, {})[metric_key] = val
                break  # lấy dòng đầu tiên khớp

    except Exception as e:
        print(f"    [!] Lỗi đọc {table_id}: {e}")
    return result


def click_prev(page):
    """Click chevron-left để lùi về kỳ cũ hơn, dùng force=True vì có overlay"""
    try:
        with page.expect_response(
            lambda r: 'financeinfo' in r.url, timeout=5000
        ):
            page.locator(
                "//*[@id='finance-content']//span[contains(@class,'fa-chevron-left')]"
            ).first.click(force=True)
        return True
    except Exception:
        return False


def ensure_quarterly_view(page):
    """Nếu trang đang hiển thị theo năm thì click sang quý"""
    try:
        labels = get_quarter_labels(page, 'table-0') or get_quarter_labels(page, 'table-1')
        # Header quý có dạng "Quý 2/2025...", header năm chỉ là "2024", "2023"...
        is_quarterly = any('quý' in lbl.lower() for lbl in labels)
        if not is_quarterly:
            page.click("xpath=//*[@id='finance-content']//a[contains(text(),'Xem theo quý')]", timeout=3000)
            page.wait_for_timeout(1000)
            print("    -> Đã chuyển sang chế độ xem theo quý")
    except Exception as e:
        print(f"    [!] Không thể xác định/chuyển chế độ xem: {e}")


def crawl_company(page, link):
    """Crawl dữ liệu tài chính theo quý cho một công ty"""
    # BCTQ = Báo cáo tài chính quý
    page.goto(f'{link}?tab=BCTQ', wait_until='domcontentloaded')
    page.wait_for_timeout(3000)
    ensure_quarterly_view(page)

    all_income = {}
    all_balance = {}

    for _ in range(7):  # tối đa 7 lần lùi (~28 quý)
        income_batch = extract_from_table(page, 'table-0', INCOME_KEYWORDS)
        balance_batch = extract_from_table(page, 'table-1', BALANCE_KEYWORDS)

        new = 0
        for q, vals in income_batch.items():
            if q not in all_income:
                all_income[q] = {}
                new += 1
            all_income[q].update(vals)

        for q, vals in balance_batch.items():
            if q not in all_balance:
                all_balance[q] = {}
                new += 1
            all_balance[q].update(vals)

        quarters_collected = len(set(list(all_income.keys()) + list(all_balance.keys())))
        if quarters_collected >= MAX_QUARTERS:
            break
        if new == 0:
            break
        if not click_prev(page):
            break
        page.wait_for_timeout(1000)

    return all_income, all_balance


with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    page = browser.new_page()

    all_rows = []

    for _, company in ck_link_df.iterrows():
        ma = company['Ma']
        link = company['Link']
        print(f'Đang crawl {ma}...')

        try:
            income_data, balance_data = crawl_company(page, link)
        except Exception as e:
            print(f"  [!] Lỗi {ma}: {e}")
            income_data, balance_data = {}, {}

        quarters = list(dict.fromkeys(
            list(income_data.keys()) + list(balance_data.keys())
        ))[:MAX_QUARTERS]

        for q in quarters:
            all_rows.append({
                'ma': ma,
                'quy': q,
                'doanh_thu': income_data.get(q, {}).get('doanh_thu', 'N/A'),
                'loi_nhuan_sau_thue': income_data.get(q, {}).get('loi_nhuan_sau_thue', 'N/A'),
                'tong_tai_san': balance_data.get(q, {}).get('tong_tai_san', 'N/A'),
                'von_chu_so_huu': balance_data.get(q, {}).get('von_chu_so_huu', 'N/A'),
            })

        print(f"  -> {ma}: {len(quarters)} quý")

    browser.close()

df_out = pd.DataFrame(all_rows, columns=[
    'ma', 'quy', 'doanh_thu', 'loi_nhuan_sau_thue', 'tong_tai_san', 'von_chu_so_huu'
])
df_out.to_csv(OUTPUT_FILE, sep='\t', index=False, encoding='utf-8')
print(f"\nHoàn thành! {len(df_out)} dòng -> {OUTPUT_FILE}")
