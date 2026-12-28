"""
SupplyNote -> Reports -> Stock Transfer Report -> kal ki date -> Show Report -> Export CSV
Phir: Stock Transfer Excel ki "Order Date" ki sabse purani date -> kal tak
      Item Wise Purchases Report (9 din se zyada ho to 2 hisson me) -> sab mail.

Env variables:
  SUPPLYNOTE_EMAIL     (zaroori)  login email / username
  SUPPLYNOTE_PASSWORD  (zaroori)  login password
  REPORT_DATE          (optional) YYYY-MM-DD, khali ho to "kal" (IST)
  HEADLESS             (optional) "0" = browser dikhega (laptop pe test ke liye)
  OUT_DIR              (optional) default "downloads"

  Optional email (agar CSV mail pe chahiye):
  SMTP_USER, SMTP_PASSWORD (Gmail App Password), MAIL_TO (comma separated)
"""

import os
import re
import smtplib
import sys
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from pathlib import Path
from zoneinfo import ZoneInfo

from playwright.sync_api import Page, TimeoutError as PWTimeout, sync_playwright

BASE_URL = "https://supplynote.in"
REPORTS_URL = f"{BASE_URL}/reports/"
REPORT_URL = f"{BASE_URL}/reports/stock-transfer-report/"
IST = ZoneInfo("Asia/Kolkata")

HEADLESS = os.getenv("HEADLESS", "1") != "0"
OUT_DIR = Path(os.getenv("OUT_DIR", "downloads"))
DEBUG_DIR = Path("debug")


def log(msg: str) -> None:
    print(f"[{datetime.now(IST):%H:%M:%S}] {msg}", flush=True)


def report_date() -> date:
    raw = (os.getenv("REPORT_DATE") or "").strip()
    if raw:
        return datetime.strptime(raw, "%Y-%m-%d").date()
    return datetime.now(IST).date() - timedelta(days=1)


def snap(page: Page, name: str) -> None:
    DEBUG_DIR.mkdir(exist_ok=True)
    try:
        page.screenshot(path=str(DEBUG_DIR / f"{name}.png"), full_page=True)
        (DEBUG_DIR / f"{name}.html").write_text(page.content(), encoding="utf-8")
    except Exception as e:  # screenshot fail hone se main error chhupna nahi chahiye
        log(f"debug snapshot fail: {e}")


# ---------------------------------------------------------------- login
def first_visible(*locators):
    for loc in locators:
        try:
            for i in range(min(loc.count(), 5)):
                el = loc.nth(i)
                if el.is_visible():
                    return el
        except Exception:
            pass
    return None


def page_ready(page: Page) -> bool:
    """Angular page sach me load hua? (login ke bina sirf {{vm...}} wala dhancha dikhta hai)"""
    try:
        return "{{vm." not in page.inner_text("body")
    except Exception:
        return False


def login(page: Page, username: str, password: str) -> None:
    log("Login page khol raha hu...")
    page.goto(f"{BASE_URL}/signin", wait_until="domcontentloaded", timeout=60_000)
    pw = page.locator("input[type='password']").first
    pw.wait_for(state="visible", timeout=40_000)
    log(f"Login form mila: {page.url}")

    log("Login kar raha hu...")
    user_box = first_visible(
        page.get_by_label(re.compile(r"user\s*name|email", re.I)),
        page.get_by_placeholder(re.compile(r"user|mail", re.I)),
        page.locator("input[name*='user' i], input[id*='user' i], input[type='email']"),
        pw.locator("xpath=preceding::input[not(@type='hidden')][1]"),
    )
    if user_box is None:
        snap(page, "step2_no_username_box")
        raise RuntimeError("Username box nahi mila")
    user_box.click()
    user_box.fill(username)
    pw.click()
    pw.fill(password)

    submit = first_visible(
        page.get_by_role("button", name=re.compile(r"log\s*in|sign\s*in|submit|continue", re.I)),
        page.locator("button[type='submit'], input[type='submit']"),
    )
    if submit:
        submit.click()
    else:
        pw.press("Enter")

    # Login page se bahar nikalne ka wait
    try:
        page.wait_for_function(
            "() => !document.querySelector(\"input[type='password']\")", timeout=45_000
        )
    except PWTimeout:
        snap(page, "step3_login_failed")
        raise RuntimeError(
            "Login ke baad bhi login page pe hi hai - username/password (Secrets) check karo"
        )
    page.wait_for_timeout(3_000)
    log(f"Login ho gaya: {page.url}")


# ---------------------------------------------------------------- navigation
# SupplyNote AngularJS (Angular Material) app hai. Asli elements:
FROM_PICKER = 'md-datepicker[ng-model="vm.report.fromdateOfLog"]'
TO_PICKER = 'md-datepicker[ng-model="vm.report.todateOfLog"]'
SHOW_BTN = 'button[ng-click="vm.stockTransferReports()"]'


def on_report_page(page: Page, timeout: int) -> bool:
    try:
        page.locator(FROM_PICKER).first.wait_for(state="visible", timeout=timeout)
    except PWTimeout:
        return False
    for _ in range(10):
        if page_ready(page):
            return True
        page.wait_for_timeout(1_000)
    return False


def close_popups(page: Page) -> None:
    """Reports page pe kabhi "OOPS" popup aata hai - uska OK dabao."""
    ok = first_visible(page.get_by_role("button", name=re.compile(r"^\s*ok\s*$", re.I)))
    if ok:
        log("Popup aaya, OK dabaya.")
        ok.click()
        page.wait_for_timeout(1_000)


def open_stock_transfer_report(page: Page) -> None:
    # Direct URL pe SupplyNote wapas Reports list pe bhej deta hai,
    # isliye wahi raasta: Reports -> search "stock transfer" -> card click
    log("Reports list khol raha hu...")
    page.goto(REPORTS_URL, wait_until="domcontentloaded", timeout=60_000)
    search = page.locator("input[placeholder='Search Report']").first
    search.wait_for(state="visible", timeout=40_000)
    page.wait_for_timeout(3_000)  # list load + koi redirect ho to ho jaye
    close_popups(page)
    search = page.locator("input[placeholder='Search Report']").first
    search.fill("stock transfer")
    page.wait_for_timeout(2_000)
    card = first_visible(
        page.get_by_text("Stock Transfer Report", exact=True),
        page.get_by_text(re.compile(r"^\s*Stock\s+Transfer\s+Report\s*$", re.I)),  # "V2" nahi
    )
    if card is None:
        snap(page, "no_report_card")
        raise RuntimeError("Reports list me 'Stock Transfer Report' card nahi mila")
    card.click()
    log("Card click kiya, report page ka wait...")

    # Page stable hone tak ruko (3 sec tak date box dikhta rahe)
    for _ in range(30):
        page.wait_for_timeout(1_000)
        if "stock-transfer" in page.url and on_report_page(page, 3_000):
            page.wait_for_timeout(3_000)
            if "stock-transfer" in page.url and on_report_page(page, 3_000):
                log(f"Stock Transfer Report khul gaya: {page.url}")
                return
    snap(page, "report_page_not_opened")
    raise RuntimeError(f"Stock Transfer Report page nahi khula, abhi page: {page.url}")


# ---------------------------------------------------------------- dates
def picker_value(page: Page, picker: str) -> str:
    try:
        return page.locator(f"{picker} input.md-datepicker-input").first.input_value(timeout=5_000)
    except PWTimeout:
        snap(page, "date_box_gone")
        raise RuntimeError(f"Date box gayab ho gaya, abhi page: {page.url}")


def same_date(text: str, d: date) -> bool:
    nums = [int(x) for x in re.findall(r"\d+", text or "")]
    return nums[:3] == [d.month, d.day, d.year] or nums[:3] == [d.day, d.month, d.year]


def set_dates(page: Page, d: date) -> None:
    page.wait_for_timeout(2_000)  # page ka data load hone do

    # Tarika 1: Angular model me seedha date set karna (sabse pakka)
    res = page.evaluate(
        """([y, m, day]) => {
            const el = document.querySelector('md-datepicker[ng-model="vm.report.fromdateOfLog"]');
            if (!window.angular || !el) return 'no-angular';
            const s = angular.element(el).scope();
            if (!s || !s.vm || !s.vm.report) return 'no-scope';
            s.$apply(() => {
                s.vm.report.fromdateOfLog = new Date(y, m, day, 0, 0, 0);
                s.vm.report.todateOfLog = new Date(y, m, day, 0, 0, 0);
            });
            return 'ok';
        }""",
        [d.year, d.month - 1, d.day],
    )
    page.wait_for_timeout(800)
    f, t = picker_value(page, FROM_PICKER), picker_value(page, TO_PICKER)
    log(f"Date set ({res}): From={f!r} To={t!r}")
    if same_date(f, d) and same_date(t, d):
        return

    # Tarika 2: box me type karna
    target = d.strftime("%m/%d/%Y")
    for picker in (FROM_PICKER, TO_PICKER):
        box = page.locator(f"{picker} input.md-datepicker-input").first
        box.click()
        box.press("Control+A")
        box.type(target, delay=50)
        box.press("Tab")
        page.keyboard.press("Escape")
    page.wait_for_timeout(800)
    f, t = picker_value(page, FROM_PICKER), picker_value(page, TO_PICKER)
    log(f"Date typed: From={f!r} To={t!r}")
    if not (same_date(f, d) and same_date(t, d)):
        snap(page, "date_not_set")
        raise RuntimeError(f"Date set nahi hui: From={f!r} To={t!r}, chahiye {target}")


# ---------------------------------------------------------------- show + export
EXPORT_BTN = 'button[ng-click="vm.createCsv()"]'


def show_and_export(page: Page, d: date) -> Path | None:
    close_popups(page)
    # Show Report -> server se /api/reports/stock-transfer ka jawab aane tak ruko.
    # SupplyNote kabhi 504 (server busy) deta hai -> 3 baar try.
    ok = False
    for attempt in range(1, 4):
        try:
            with page.expect_response(
                lambda r: "/api/reports/stock-transfer" in r.url and r.request.method == "POST",
                timeout=180_000,
            ) as resp_info:
                page.locator(SHOW_BTN).first.click()
                log(f"Show Report click kiya (try {attempt}/3), data ka wait...")
            status = resp_info.value.status
        except PWTimeout:
            status = "timeout"
        log(f"Server ka jawab: {status}")
        if status == 200:
            ok = True
            break
        close_popups(page)
        if attempt < 3:
            log("Server busy/error - 30 sec baad dobara try...")
            page.wait_for_timeout(30_000)
    if not ok:
        snap(page, "server_error")
        raise RuntimeError(f"SupplyNote server ne 3 baar me report nahi di (last: {status})")
    page.wait_for_timeout(3_000)  # table render hone do

    export = page.locator(EXPORT_BTN)
    no_rec = page.get_by_text("No Records Found", exact=False)
    for i in range(60):
        if first_visible(export):
            break
        if i > 3 and first_visible(no_rec):
            log(f"{d}: No Records Found - download karne ko kuch nahi hai.")
            return None
        page.wait_for_timeout(1_000)
    btn = first_visible(export)
    if btn is None:
        snap(page, "no_export_button")
        raise RuntimeError("Data aaya par Export CSV button nahi dikha")
    log("Report aa gayi, Export CSV dabaya (file banne me ~30 sec)...")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dl = None
    for attempt in range(1, 3):
        try:
            with page.expect_download(timeout=240_000) as dl_info:
                btn.click()
            dl = dl_info.value
            break
        except PWTimeout:
            log(f"Export try {attempt}/2 me file nahi aayi")
            close_popups(page)
            btn = first_visible(page.locator(EXPORT_BTN)) or btn
    if dl is None:
        snap(page, "export_no_download")
        raise RuntimeError("Export CSV 2 baar dabaya par file download nahi hui")
    ext = Path(dl.suggested_filename).suffix or ".xlsx"  # SupplyNote .xlsx deta hai
    out = OUT_DIR / f"stock_transfer_report_{d:%Y-%m-%d}{ext}"
    dl.save_as(out)
    log(f"Download ho gaya: {out} ({out.stat().st_size} bytes, SupplyNote naam: {dl.suggested_filename})")
    return out


# ---------------------------------------------------------------- order date
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_any_date(v) -> date | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    if isinstance(v, (int, float)) and 20000 < v < 80000:  # Excel serial number
        return date(1899, 12, 30) + timedelta(days=int(v))
    t = str(v).strip()
    m = re.search(r"(\d{4})-(\d{1,2})-(\d{1,2})", t)
    if m:
        return date(int(m[1]), int(m[2]), int(m[3]))
    m = re.search(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", t)  # SupplyNote: DD/MM/YYYY
    if m:
        dd, mm, yy = int(m[1]), int(m[2]), int(m[3])
        if mm > 12:  # galti se MM/DD ho to
            dd, mm = mm, dd
        return date(yy, mm, dd)
    m = re.search(r"([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})", t)  # Dec 18, 2026
    if m and m[1].lower() in MONTHS:
        return date(int(m[3]), MONTHS[m[1].lower()], int(m[2]))
    m = re.search(r"(\d{1,2})[\s-]+([A-Za-z]{3})[a-z]*[\s,-]+(\d{4})", t)  # 18 Dec 2026
    if m and m[2].lower() in MONTHS:
        return date(int(m[3]), MONTHS[m[2].lower()], int(m[1]))
    return None


def min_order_date(path: Path) -> date | None:
    from openpyxl import load_workbook

    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb.active
    col = None
    headers = []
    dates, bad = [], []
    for r, row in enumerate(ws.iter_rows(values_only=True)):
        if col is None:
            if r > 25:
                break
            for c, v in enumerate(row):
                if isinstance(v, str) and re.fullmatch(r"\s*order\s*date\s*", v, re.I):
                    col = c
                    break
            if col is None and any(row):
                headers = [str(v) for v in row if v]
            continue
        if col < len(row) and row[col] not in (None, ""):
            dt = parse_any_date(row[col])
            (dates if dt else bad).append(dt or row[col])
    wb.close()
    if col is None:
        raise RuntimeError(f"Stock Transfer Excel me 'Order Date' column nahi mila. Columns: {headers[:40]}")
    if bad:
        log(f"Order Date ki {len(bad)} values samajh nahi aayi, jaise: {bad[:3]}")
    if not dates:
        return None
    mn = min(dates)
    log(f"Order Date: {len(dates)} rows, sabse purani {mn:%d-%m-%Y}, sabse nayi {max(dates):%d-%m-%Y}")
    return mn


def plan_ranges(start: date, end: date) -> list[tuple[date, date]]:
    start = min(start, end)
    days = (end - start).days + 1
    if days <= 9:
        return [(start, end)]
    half = (days + 1) // 2
    return [(start, start + timedelta(days=half - 1)), (start + timedelta(days=half), end)]


# ---------------------------------------------------------------- item wise purchase report
IW_FROM = 'md-datepicker[ng-model="vm.report.fromDate"]'
IW_TO = 'md-datepicker[ng-model="vm.report.toDate"]'
IW_SHOW = 'button[ng-click="vm.getItemWiseReports()"]'


def open_item_wise_report(page: Page) -> None:
    log("Item Wise Purchases Report khol raha hu...")
    page.goto(REPORTS_URL, wait_until="domcontentloaded", timeout=60_000)
    search = page.locator("input[placeholder='Search Report']").first
    search.wait_for(state="visible", timeout=40_000)
    page.wait_for_timeout(3_000)
    close_popups(page)
    page.locator("input[placeholder='Search Report']").first.fill("item wise purchase")
    page.wait_for_timeout(2_000)
    # "Item Wise Purchase Report V2" nahi - Purchases wala (jispe aapka star hai)
    card = first_visible(
        page.get_by_text("Item Wise Purchases Report", exact=True),
        page.get_by_text(re.compile(r"^\s*Item\s+Wise\s+Purchases\s+Report\s*$", re.I)),
    )
    if card is None:
        snap(page, "no_itemwise_card")
        raise RuntimeError("Reports list me 'Item Wise Purchases Report' card nahi mila")
    card.click()
    for _ in range(30):
        page.wait_for_timeout(1_000)
        if "item-wise-report/purchases" in page.url:
            try:
                page.locator(IW_FROM).first.wait_for(state="visible", timeout=3_000)
                if page_ready(page):
                    page.wait_for_timeout(2_000)
                    log(f"Item Wise Purchases Report khul gaya: {page.url}")
                    return
            except PWTimeout:
                pass
    snap(page, "itemwise_not_opened")
    raise RuntimeError(f"Item Wise Purchases Report nahi khula, abhi page: {page.url}")


def set_item_dates(page: Page, start: date, end: date) -> None:
    page.evaluate(
        """([a, b]) => {
            const el = document.querySelector('md-datepicker[ng-model="vm.report.fromDate"]');
            const s = angular.element(el).scope();
            s.$apply(() => {
                s.vm.report.fromDate = new Date(a[0], a[1], a[2], 0, 0, 0);
                s.vm.report.toDate = new Date(b[0], b[1], b[2], 0, 0, 0);
            });
        }""",
        [[start.year, start.month - 1, start.day], [end.year, end.month - 1, end.day]],
    )
    page.wait_for_timeout(800)
    f = page.locator(f"{IW_FROM} input.md-datepicker-input").first.input_value(timeout=5_000)
    t = page.locator(f"{IW_TO} input.md-datepicker-input").first.input_value(timeout=5_000)
    log(f"Item Wise dates: Created From={f!r} Till={t!r}")
    if not (same_date(f, start) and same_date(t, end)):
        snap(page, "itemwise_date_not_set")
        raise RuntimeError(f"Item Wise date set nahi hui: {f!r} - {t!r}")


def item_show_and_export(page: Page, start: date, end: date, out_dir: Path = OUT_DIR) -> Path | None:
    close_popups(page)
    ok, status = False, None
    for attempt in range(1, 4):
        try:
            with page.expect_response(
                lambda r: "/api/reports/itemWise" in r.url and "sendAll" not in r.url,
                timeout=240_000,
            ) as resp_info:
                page.locator(IW_SHOW).first.click()
                log(f"Item Wise Show Report (try {attempt}/3), data ka wait...")
            status = resp_info.value.status
        except PWTimeout:
            status = "timeout"
        log(f"Server ka jawab: {status}")
        if status == 200:
            ok = True
            break
        close_popups(page)
        if attempt < 3:
            page.wait_for_timeout(30_000)
    if not ok:
        snap(page, "itemwise_server_error")
        raise RuntimeError(f"Item Wise report server se nahi aayi (last: {status})")
    page.wait_for_timeout(3_000)

    export = page.locator(EXPORT_BTN)
    no_rec = page.get_by_text("No Records Found", exact=False)
    for i in range(60):
        if first_visible(export):
            break
        if i > 3 and first_visible(no_rec):
            log(f"Item Wise {start:%d-%m} se {end:%d-%m}: No Records Found")
            return None
        page.wait_for_timeout(1_000)
    btn = first_visible(export)
    if btn is None:
        snap(page, "itemwise_no_export")
        raise RuntimeError("Item Wise report aayi par Export CSV button nahi dikha")

    log("Item Wise Export CSV dabaya (bada data - kuch minute lag sakte hain)...")
    dl = None
    for attempt in range(1, 3):
        try:
            with page.expect_download(timeout=300_000) as dl_info:
                btn.click()
            dl = dl_info.value
            break
        except PWTimeout:
            log(f"Item Wise export try {attempt}/2 me file nahi aayi")
            close_popups(page)
            btn = first_visible(page.locator(EXPORT_BTN)) or btn
    if dl is None:
        snap(page, "itemwise_no_download")
        raise RuntimeError("Item Wise Export 2 baar dabaya par file download nahi hui")
    ext = Path(dl.suggested_filename).suffix or ".xlsx"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"item_wise_purchase_{start:%Y-%m-%d}_to_{end:%Y-%m-%d}{ext}"
    dl.save_as(out)
    log(f"Download ho gaya: {out} ({out.stat().st_size} bytes)")
    return out


# ---------------------------------------------------------------- day-wise + merge
PARTS_DIR = Path("parts")  # ek-ek din ki files (mail/artifact me nahi jaati)
TOTAL_RE = re.compile(r"^\s*(grand\s*)?total\s*:?\s*$", re.I)


def _header_index(rows: list) -> int:
    for i, row in enumerate(rows[:30]):
        if sum(1 for v in row if v not in (None, "")) >= 5:
            return i
    return 0


def merge_xlsx(parts: list[Path], out: Path) -> Path:
    """Ek-ek din ki Item Wise Excel files ko ek file me jodo (header ek baar)."""
    from openpyxl import Workbook, load_workbook

    wb_out = Workbook(write_only=True)
    ws_out = wb_out.create_sheet("Item Wise Purchase")
    rows_written = 0
    for i, part in enumerate(parts):
        wb = load_workbook(part, read_only=True, data_only=True)
        rows = [list(r) for r in wb.active.iter_rows(values_only=True)]
        wb.close()
        h = _header_index(rows)
        keep = rows if i == 0 else rows[h + 1:]
        for r_i, row in enumerate(keep):
            is_data = (i > 0) or (r_i > h)
            if is_data and any(isinstance(v, str) and TOTAL_RE.match(v) for v in row[:4]):
                continue  # din-wise "Total" line jode hue file me galat hogi
            if is_data and not any(v not in (None, "") for v in row):
                continue
            ws_out.append(row)
            rows_written += is_data
    wb_out.save(out)
    log(f"Jodi hui file: {out.name} ({rows_written} rows, {len(parts)} din)")
    return out


def item_wise_by_days(page: Page, ranges: list[tuple[date, date]], notes: list[str]) -> list[Path]:
    """Har din ka export alag (bada export atakta hai), phir har range ki 1 file."""
    PARTS_DIR.mkdir(exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    results = []
    for a, b in ranges:
        day_files = []
        day = a
        while day <= b:
            f = None
            for attempt in range(1, 3):
                try:
                    set_item_dates(page, day, day)
                    f = item_show_and_export(page, day, day, out_dir=PARTS_DIR)
                    break
                except Exception as e:
                    log(f"Item Wise {day:%d-%m} try {attempt}/2 fail: {e}")
                    if attempt == 2:
                        raise
                    open_item_wise_report(page)  # page dobara khol ke try
            if f:
                day_files.append(f)
            else:
                log(f"Item Wise {day:%d-%m}: koi data nahi")
            day += timedelta(days=1)
        if not day_files:
            notes.append(f"Item Wise {a:%d-%m-%Y} se {b:%d-%m-%Y}: koi data nahi mila.")
            continue
        out = OUT_DIR / f"item_wise_purchase_{a:%Y-%m-%d}_to_{b:%Y-%m-%d}.xlsx"
        results.append(merge_xlsx(day_files, out))
    return results


# ---------------------------------------------------------------- email
XLSX = ("application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet")
MAX_MAIL_BYTES = 20 * 1024 * 1024  # Gmail limit 25 MB, thoda margin


def email_files(files: list[Path], d: date, notes: list[str]) -> None:
    user = (os.getenv("SMTP_USER") or "").strip()
    pwd = (os.getenv("SMTP_PASSWORD") or "").replace(" ", "").strip()
    to = (os.getenv("MAIL_TO") or "").strip()
    missing = [n for n, v in (("SMTP_USER", user), ("SMTP_PASSWORD", pwd), ("MAIL_TO", to)) if not v]
    if missing:
        log(f"Email NAHI bheja - ye secrets nahi mile: {', '.join(missing)}")
        return
    files = [f for f in files if f]
    big = [f for f in files if f.stat().st_size > MAX_MAIL_BYTES]
    for f in big:
        notes.append(f"{f.name} 20 MB se badi hai, mail me nahi aa sakti - GitHub Artifacts se download karo.")
    files = [f for f in files if f not in big]
    total = sum(f.stat().st_size for f in files)
    batches = [files] if total <= MAX_MAIL_BYTES else [[f] for f in files]

    with smtplib.SMTP_SSL(os.getenv("SMTP_HOST", "smtp.gmail.com"), 465) as s:
        s.login(user, pwd)
        for i, batch in enumerate(batches or [[]], 1):
            msg = EmailMessage()
            part = f" ({i}/{len(batches)})" if len(batches) > 1 else ""
            tag = "[ADHURA] " if any(n.startswith("ADHURA") for n in notes) else ""
            msg["Subject"] = f"{tag}SupplyNote Reports - {d:%d %b %Y}{part}"
            msg["From"] = user
            msg["To"] = to
            body = [f"SupplyNote reports ({d:%d-%m-%Y}):", ""]
            body += [f"- {f.name}" for f in batch]
            if notes:
                body += ["", *notes]
            msg.set_content("\n".join(body))
            for f in batch:
                mt, st = XLSX if f.suffix.lower() == ".xlsx" else ("text", "csv")
                msg.add_attachment(f.read_bytes(), maintype=mt, subtype=st, filename=f.name)
            s.send_message(msg)
            log(f"Email{part} bhej diya: {to} ({len(batch)} file)")


# ---------------------------------------------------------------- main
def main() -> int:
    email = os.environ.get("SUPPLYNOTE_EMAIL")
    password = os.environ.get("SUPPLYNOTE_PASSWORD")
    if not email or not password:
        print("SUPPLYNOTE_EMAIL / SUPPLYNOTE_PASSWORD set nahi hai.", file=sys.stderr)
        return 2

    d = report_date()
    log(f"Report date: {d:%d-%m-%Y}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS)
        context = browser.new_context(
            accept_downloads=True,
            user_agent=(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
            viewport={"width": 1600, "height": 900},
            timezone_id="Asia/Kolkata",
            locale="en-IN",
        )
        page = context.new_page()
        page.set_default_timeout(30_000)
        try:
            login(page, email, password)
            open_stock_transfer_report(page)
            set_dates(page, d)
            st_file = show_and_export(page, d)
            files, notes = [st_file], []

            # ---- Item Wise Purchases Report: Order Date (min) se kal tak
            item_error = None
            try:
                start = min_order_date(st_file) if st_file else None
                if start is None:
                    notes.append("Stock Transfer me Order Date nahi mili, isliye Item Wise report nahi nikali.")
                    log(notes[-1])
                else:
                    ranges = plan_ranges(start, d)
                    days = (d - min(start, d)).days + 1
                    log(f"Item Wise range: {min(start, d):%d-%m-%Y} se {d:%d-%m-%Y} ({days} din) -> {len(ranges)} file")
                    open_item_wise_report(page)
                    files += item_wise_by_days(page, ranges, notes)
            except Exception as e:  # Stock Transfer to phir bhi mail ho
                item_error = e
                log(f"ERROR (Item Wise): {e}")
                snap(page, "itemwise_failure")
                notes.append(f"ADHURA: Item Wise report nahi ban payi ({e}). 11:30 wala run dobara try karega.")

            email_files(files, d, notes)
            if item_error:
                raise item_error  # run ❌ dikhe, taaki 11:30 wala run dobara try kare
            return 0
        except (PWTimeout, Exception) as e:
            log(f"ERROR: {e}")
            snap(page, "failure")
            raise
        finally:
            context.close()
            browser.close()


if __name__ == "__main__":
    sys.exit(main())
