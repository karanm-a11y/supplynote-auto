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


def login(page: Page, username: str, password: str) -> None:
    log("Report page khol raha hu...")
    page.goto(REPORT_URL, wait_until="domcontentloaded", timeout=60_000)
    page.wait_for_timeout(5_000)  # React app ko load hone do
    log(f"Page: {page.url} | title: {page.title()!r}")

    if page.locator("input[type='password']").count() == 0 and "/signin" not in page.url \
            and page.locator('md-datepicker').count():
        log("Pehle se logged in.")
        return

    # SupplyNote login page: "Username" + "Password" + "Log In"
    pw = page.locator("input[type='password']").first
    try:
        pw.wait_for(state="visible", timeout=25_000)
    except PWTimeout:
        log("Password box nahi mila, homepage se Login try kar raha hu...")
        snap(page, "step1_no_login_form")
        page.goto(BASE_URL, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(4_000)
        link = first_visible(
            page.get_by_role("link", name=re.compile(r"log\s*in|sign\s*in", re.I)),
            page.get_by_role("button", name=re.compile(r"log\s*in|sign\s*in", re.I)),
        )
        if link:
            link.click()
        pw.wait_for(state="visible", timeout=30_000)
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
        return True
    except PWTimeout:
        return False


def open_stock_transfer_report(page: Page) -> None:
    page.goto(REPORT_URL, wait_until="domcontentloaded", timeout=60_000)
    if on_report_page(page, 15_000):
        log("Stock Transfer Report khul gaya (direct URL).")
        return

    # Jaise aap karte ho: Reports -> search "stock transfer" -> card click
    log("Reports list se Stock Transfer Report khol raha hu...")
    if "/reports" not in page.url:
        page.goto(REPORTS_URL, wait_until="domcontentloaded", timeout=60_000)
    search = page.locator("input[placeholder='Search Report']").first
    search.wait_for(state="visible", timeout=30_000)
    search.fill("stock transfer")
    page.wait_for_timeout(1_500)
    card = page.get_by_text("Stock Transfer Report", exact=True)
    if card.count() == 0:
        card = page.get_by_text(re.compile(r"Stock\s+Transfer\s+Report", re.I))
    card.first.click()
    if not on_report_page(page, 30_000):
        snap(page, "report_page_not_opened")
        raise RuntimeError("Stock Transfer Report page nahi khula")
    log(f"Stock Transfer Report khul gaya: {page.url}")


# ---------------------------------------------------------------- dates
def picker_value(page: Page, picker: str) -> str:
    return page.locator(f"{picker} input.md-datepicker-input").first.input_value()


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
def show_and_export(page: Page, d: date) -> Path | None:
    page.locator(SHOW_BTN).first.click()
    log("Show Report click kiya, data ka wait...")

    export = page.get_by_role("button", name=re.compile("export", re.I))
    no_rec = page.get_by_text("No Records Found", exact=False)
    for _ in range(90):  # max ~90 sec
        if first_visible(export):
            break
        if first_visible(no_rec):
            log(f"{d}: No Records Found - download karne ko kuch nahi hai.")
            return None
        page.wait_for_timeout(1_000)
    btn = first_visible(export, page.get_by_text(re.compile(r"export", re.I)))
    if btn is None:
        snap(page, "no_export_button")
        raise RuntimeError("Report aaya par Export button nahi mila")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"stock_transfer_report_{d:%Y-%m-%d}.csv"
    btn_text = (btn.inner_text() or "").lower()
    log(f"Export button: {btn_text.strip()!r}")
    try:
        with page.expect_download(timeout=120_000) as dl_info:
            btn.click()
            if "csv" not in btn_text:  # Export ek menu kholta hai -> "CSV" option
                page.wait_for_timeout(1_000)
                opt = first_visible(
                    page.get_by_role("menuitem", name=re.compile("csv", re.I)),
                    page.get_by_role("button", name=re.compile("csv", re.I)),
                    page.get_by_text(re.compile(r"csv", re.I)),
                )
                if opt:
                    opt.click()
    except PWTimeout:
        snap(page, "export_no_download")
        raise RuntimeError("Export click kiya par file download nahi hui")
    dl_info.value.save_as(out)
    log(f"Download ho gaya: {out} ({out.stat().st_size} bytes)")
    return out


# ---------------------------------------------------------------- optional email
def email_file(path: Path, d: date) -> None:
    user, pwd, to = os.getenv("SMTP_USER"), os.getenv("SMTP_PASSWORD"), os.getenv("MAIL_TO")
    if not (user and pwd and to):
        return
    msg = EmailMessage()
    msg["Subject"] = f"Stock Transfer Report - {d:%d %b %Y}"
    msg["From"] = user
    msg["To"] = to
    msg.set_content(f"SupplyNote Stock Transfer Report ({d:%d-%m-%Y}) attached hai.")
    msg.add_attachment(path.read_bytes(), maintype="text", subtype="csv", filename=path.name)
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
