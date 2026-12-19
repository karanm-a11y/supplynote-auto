"""
SupplyNote -> Reports -> Stock Transfer Report -> kal ki date -> Show Report -> Export CSV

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


# ---------------------------------------------------------------- optional email
def email_file(path: Path, d: date) -> None:
    user = (os.getenv("SMTP_USER") or "").strip()
    pwd = (os.getenv("SMTP_PASSWORD") or "").replace(" ", "").strip()
    to = (os.getenv("MAIL_TO") or "").strip()
    missing = [n for n, v in (("SMTP_USER", user), ("SMTP_PASSWORD", pwd), ("MAIL_TO", to)) if not v]
    if missing:
        log(f"Email NAHI bheja - ye secrets nahi mile: {', '.join(missing)}")
        return
    msg = EmailMessage()
    msg["Subject"] = f"Stock Transfer Report - {d:%d %b %Y}"
    msg["From"] = user
    msg["To"] = to
    msg.set_content(f"SupplyNote Stock Transfer Report ({d:%d-%m-%Y}) attached hai.")
    if path.suffix.lower() == ".xlsx":
        mt, st = "application", "vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        mt, st = "text", "csv"
    msg.add_attachment(path.read_bytes(), maintype=mt, subtype=st, filename=path.name)
    log(f"Email bhej raha hu {user} se {to} ko...")
    with smtplib.SMTP_SSL(os.getenv("SMTP_HOST", "smtp.gmail.com"), 465) as s:
        s.login(user, pwd)
        s.send_message(msg)
    log(f"Email bhej diya: {to}")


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
            out = show_and_export(page, d)
            if out:
                email_file(out, d)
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
