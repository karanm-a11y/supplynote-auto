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

    if page.get_by_role("button", name=re.compile("show report", re.I)).count():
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
def open_stock_transfer_report(page: Page) -> None:
    # Seedha URL try karo; na chale to Reports -> search "stock" -> card click
    page.goto(REPORT_URL, wait_until="domcontentloaded", timeout=60_000)
    try:
        page.get_by_role("button", name=re.compile("show report", re.I)).wait_for(timeout=20_000)
        return
    except PWTimeout:
        pass
    log("Direct URL nahi chala, Reports page se ja raha hu...")
    page.goto(REPORTS_URL, wait_until="networkidle")
    page.get_by_text("Stock Transfer Report", exact=False).first.click()
    page.get_by_role("button", name=re.compile("show report", re.I)).wait_for(timeout=30_000)


# ---------------------------------------------------------------- date picker
def date_input(page: Page, label: str):
    by_label = page.get_by_label(label, exact=True)
    if by_label.count():
        return by_label.first
    # Fallback: "From"/"To" text ke paas wala pehla input
    return page.locator(
        f"xpath=(//*[normalize-space(text())='{label}']/ancestor::*[.//input][1]//input)[1]"
    )


def set_date(page: Page, label: str, d: date) -> None:
    target = d.strftime("%m/%d/%Y")  # screen pe format 12/18/2026 hai
    page.wait_for_timeout(2_000)

    # SupplyNote pe date ek text + dropdown hai, normal <input> nahi bhi ho sakta.
    # Agar page pe pehle se "From 12/18/2026" dikh raha hai to kuch badalna nahi.
    body = page.inner_text("body")
    if re.search(rf"\b{label}\b\s*{re.escape(target)}", body):
        log(f"{label}: pehle se {target} (page text)")
        return

    box = date_input(page, label)
    try:
        box.wait_for(state="visible", timeout=8_000)
    except PWTimeout:
        snap(page, f"date_{label}")
        shown = re.findall(rf"\b{label}\b\s*(\d{{1,2}}/\d{{1,2}}/\d{{4}})", body)
        raise RuntimeError(
            f"{label} date box nahi mila. Page pe dikh raha: {shown or 'kuch nahi'}, chahiye {target}"
        )

    if box.input_value() == target:
        log(f"{label}: pehle se {target}")
        return

    # Tarika 1: seedha type karna (MUI keyboard date picker)
    if box.get_attribute("readonly") is None:
        box.click()
        box.press("Control+A")
        box.type(target.replace("/", ""), delay=40)  # kuch pickers "/" khud lagate hain
        if box.input_value() != target:
            box.press("Control+A")
            box.type(target, delay=40)
        box.press("Tab")
        page.keyboard.press("Escape")
        if box.input_value() == target:
            log(f"{label}: {target} (typed)")
            return

    # Tarika 2: calendar popup se date click karna
    log(f"{label}: calendar se select kar raha hu...")
    box.click()
    popup = page.locator(
        ".MuiPickersPopper-root, .MuiPopover-paper, .MuiDialog-paper, [role='dialog']"
    ).last
    popup.wait_for(state="visible", timeout=10_000)

    month_title = d.strftime("%B %Y")  # e.g. "December 2026"
    for _ in range(12):
        if popup.get_by_text(month_title, exact=False).count():
            break
        prev = popup.locator(
            "button[aria-label*='previous' i], button[title*='previous' i]"
        ).first
        prev.click()
        page.wait_for_timeout(300)

    day_btn = popup.locator(
        "button:not([disabled]):not([class*='Outside']):not([class*='hidden'])"
    ).filter(has_text=re.compile(rf"^\s*{d.day}\s*$")).first
    day_btn.click()

    ok = popup.get_by_role("button", name=re.compile(r"^(ok|apply|done)$", re.I))
    if ok.count():
        ok.first.click()
    page.wait_for_timeout(500)

    got = box.input_value()
    if got != target:
        raise RuntimeError(f"{label} date set nahi hui: chahiye {target}, mila {got!r}")
    log(f"{label}: {target} (calendar)")


# ---------------------------------------------------------------- show + export
def show_and_export(page: Page, d: date) -> Path | None:
    page.get_by_role("button", name=re.compile("show report", re.I)).click()
    log("Show Report click kiya, data ka wait...")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(3_000)

    if page.get_by_text("No Records Found", exact=False).is_visible():
        log(f"{d}: No Records Found — download karne ko kuch nahi hai.")
        return None

    export = page.get_by_role("button", name=re.compile("export", re.I))
    if export.count() == 0:
        export = page.get_by_text(re.compile(r"export", re.I))
    export = export.first
    export.wait_for(state="visible", timeout=30_000)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"stock_transfer_report_{d:%Y-%m-%d}.csv"

    with page.expect_download(timeout=120_000) as dl_info:
        btn_text = (export.inner_text() or "").lower()
        export.click()
        if "csv" not in btn_text:  # Export ek menu kholta hai -> "CSV" option
            csv_opt = page.get_by_text(re.compile(r"^\s*(export\s*(as\s*)?)?csv\s*$", re.I))
            csv_opt.first.click(timeout=10_000)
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
            set_date(page, "From", d)
            set_date(page, "To", d)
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
