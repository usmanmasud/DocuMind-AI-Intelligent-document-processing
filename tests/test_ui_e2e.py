"""Browser end-to-end test: a real server, a real Chromium, the full reviewer workflow.

Skipped automatically if Playwright's Chromium is not installed
(install with: python -m playwright install chromium).
"""

from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

sync_api = pytest.importorskip("playwright.sync_api")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def server(tmp_path_factory):
    port = _free_port()
    data_dir = tmp_path_factory.mktemp("uidata")
    env = dict(os.environ, DOCUMIND_DATA_DIR=str(data_dir), DOCUMIND_ENGINE="rules", DOCUMIND_SIGNUP="open")
    # Server output goes to a file: an unread pipe fills up and blocks the server.
    log = open(data_dir / "server.log", "wb")
    proc = subprocess.Popen([sys.executable, "run.py", "--port", str(port)], cwd=ROOT, env=env,
                            stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            urllib.request.urlopen(f"{base}/api/health", timeout=1)
            break
        except OSError:
            if proc.poll() is not None:
                raise RuntimeError((data_dir / "server.log").read_text(errors="replace"))
            time.sleep(0.2)
    else:
        proc.kill()
        raise RuntimeError("server did not start")
    yield base
    proc.terminate()
    proc.wait(timeout=10)
    log.close()


@pytest.fixture(scope="module")
def browser():
    with sync_api.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001
            pytest.skip(f"Chromium not available: {e}")
        yield b
        b.close()


PASSWORD = "correct horse battery"


def watch_errors(page):
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    # Expected 401/422 responses (signed-out check, wrong password) are logged as "Failed to load resource";
    # anything else, such as a script error or a blocked resource (CSP), fails the test.
    page.on("console", lambda m: m.type == "error" and "Failed to load resource" not in m.text and errors.append(m.text))
    return errors


def test_full_journey(server, browser, samples):
    expect = sync_api.expect
    page = browser.new_page()
    errors = watch_errors(page)

    # A visitor sees the landing page and creates a workspace.
    page.goto(server)
    expect(page.get_by_role("heading", name="Stop keying documents by hand.")).to_be_visible()
    page.get_by_test_id("cta-signup").click()
    page.get_by_test_id("signup-name").fill("Ada Owner")
    page.get_by_test_id("signup-workspace").fill("Acme Insurance")
    page.get_by_test_id("signup-email").fill("ada@example.com")
    page.get_by_test_id("signup-password").fill("short")
    page.get_by_test_id("signup-submit").click()
    assert page.get_by_test_id("signup-password").evaluate("el => !el.validity.valid")  # browser blocks it
    page.get_by_test_id("signup-password").fill("12345678")
    page.get_by_test_id("signup-submit").click()
    expect(page.get_by_test_id("form-error")).to_contain_text("easy to guess")  # server-side check
    page.get_by_test_id("signup-password").fill(PASSWORD)
    page.get_by_test_id("signup-submit").click()

    # Signed in: dashboard with the getting-started checklist.
    expect(page.get_by_role("heading", name="Hello, Ada")).to_be_visible()
    expect(page.get_by_test_id("workspace-name")).to_have_text("Acme Insurance")
    expect(page.get_by_test_id("getting-started")).to_contain_text("0/3 done")
    expect(page.get_by_test_id("engine-badge")).to_contain_text("Offline rules")
    expect(page.get_by_test_id("kpi-total")).to_have_text("0")

    # Upload the whole sample batch through the file picker and wait for processing.
    page.locator("nav a[data-nav=upload]").click()
    page.get_by_test_id("file-input").set_input_files(sorted(str(p) for p in samples.iterdir() if not p.name.startswith("scanned_")))
    rows = page.locator("#batch [data-testid=doc-row]")
    expect(rows).to_have_count(10, timeout=20000)
    expect(page.locator("#batch .spinner")).to_have_count(0, timeout=30000)
    expect(page.locator("#review-count")).to_have_text("1")

    page.locator("nav a[data-nav=dashboard]").click()
    expect(page.get_by_test_id("kpi-total")).to_have_text("10")
    expect(page.get_by_test_id("kpi-review")).to_have_text("1")
    expect(page.get_by_test_id("getting-started")).to_contain_text("1/3 done")

    # Filter the document list.
    page.locator("nav a[data-nav=documents]").click()
    page.locator("select[name=doc_type]").select_option("invoice")
    expect(page.get_by_test_id("doc-row")).to_have_count(3)
    page.get_by_test_id("search").fill("Okafor")
    page.get_by_role("button", name="Filter").click()
    page.locator("select[name=doc_type]").select_option("")
    expect(page.get_by_test_id("doc-row")).to_have_count(1)

    # Open the invoice that failed validation, fix it and approve it.
    page.locator("nav a[data-nav=documents]").click()
    page.locator("[data-testid=doc-row][data-filename='invoice_bad_math_INV-9001.pdf'] a").click()
    expect(page.get_by_test_id("doc-title")).to_have_text("invoice_bad_math_INV-9001.pdf")
    expect(page.get_by_test_id("doc-queue")).to_have_text("exceptions")
    expect(page.locator("[data-code=total_mismatch]")).to_be_visible()
    expect(page.locator("#preview")).to_have_attribute("src", re.compile("^blob:"))
    page.locator("#f-total").fill("1944")
    page.locator("#f-due_date").fill("2026-03-12")
    page.locator("#f-po_number").fill("PO-5000")
    page.locator(".line-items tbody tr").nth(1).locator("[data-li=unit_price]").fill("300")
    page.get_by_test_id("save-fields").click()
    expect(page.get_by_test_id("doc-queue")).to_have_text("accounts-payable")
    expect(page.locator("[data-code=total_mismatch]")).to_have_count(0)
    page.get_by_test_id("approve").click()
    expect(page.get_by_test_id("status-badge").first).to_have_text("Approved")
    expect(page.locator(".timeline")).to_contain_text("Ada Owner approved it")

    # Reject the receipt: a dialog asks for the reason.
    page.locator("nav a[data-nav=documents]").click()
    page.locator("[data-testid=doc-row][data-filename='receipt_officemart.txt'] a").click()
    page.get_by_test_id("reject").click()
    page.get_by_test_id("modal-confirm").click()
    expect(page.locator(".modal-error")).to_contain_text("required")
    page.locator("#m-comment").fill("Personal expense")
    page.get_by_test_id("modal-confirm").click()
    expect(page.get_by_test_id("status-badge").first).to_have_text("Rejected")

    # Compare contract versions, then match an invoice to its PO.
    page.locator("nav a[data-nav=compare]").click()
    page.get_by_test_id("cmp-a").select_option(label="contract_msa_v1.pdf (Contract)")
    page.get_by_test_id("cmp-b").select_option(label="contract_msa_v2.pdf (Contract)")
    page.get_by_test_id("cmp-run").click()
    expect(page.get_by_test_id("fields-changed")).not_to_have_text("0")
    expect(page.get_by_test_id("field-diffs")).to_contain_text("Delaware")
    page.get_by_test_id("cmp-a").select_option(label="invoice_acme_INV-2041.pdf (Invoice)")
    page.get_by_test_id("cmp-b").select_option(label="purchase_order_PO-7781.pdf (Purchase order)")
    page.get_by_test_id("cmp-run").click()
    expect(page.get_by_test_id("match-overall")).to_have_text("Pass")

    # Create a routing rule.
    page.locator("nav a[data-nav=rules]").click()
    page.get_by_test_id("rule-name").fill("VIP claimant")
    page.get_by_test_id("rule-queue").fill("vip-claims")
    page.locator(".cond-row [data-c=field]").fill("fields.claimant_name")
    page.locator(".cond-row [data-c=op]").select_option("contains")
    page.locator(".cond-row [data-c=value]").fill("Okafor")
    page.get_by_test_id("rule-save").click()
    expect(page.get_by_test_id("rules-table")).to_contain_text("VIP claimant")

    # Invite a reviewer and grab the link from the share dialog.
    page.locator("nav a[data-nav=team]").click()
    page.get_by_test_id("invite-btn").click()
    page.locator("#m-email").fill("rita@example.com")
    page.locator("#m-role").select_option("reviewer")
    page.get_by_test_id("modal-confirm").click()
    link = page.get_by_test_id("share-link").input_value()
    assert "#/invite/" in link
    page.get_by_test_id("modal-confirm").click()
    expect(page.get_by_test_id("invites-table")).to_contain_text("rita@example.com")

    # The reviewer opens the link in their own browser and joins.
    rita_ctx = browser.new_context()
    rita = rita_ctx.new_page()
    rita_errors = watch_errors(rita)
    rita.goto(link)
    expect(rita.get_by_role("heading", name="Join Acme Insurance")).to_be_visible()
    rita.get_by_test_id("invite-name").fill("Rita Reviewer")
    rita.get_by_test_id("invite-password").fill(PASSWORD)
    rita.get_by_test_id("invite-submit").click()
    expect(rita.get_by_role("heading", name="Hello, Rita")).to_be_visible()
    expect(rita.locator("nav a[data-nav=settings]")).to_be_hidden()
    expect(rita.locator("nav a[data-nav=upload]")).to_be_visible()
    rita.locator("nav a[data-nav=rules]").click()
    expect(rita.get_by_test_id("rules-table")).to_be_visible()
    expect(rita.get_by_test_id("rule-form")).to_have_count(0)
    rita_ctx.close()

    # The owner sees Rita in the team and the audit log records everything with real names.
    page.locator("nav a[data-nav=team]").click()
    expect(page.get_by_test_id("members-table")).to_contain_text("Rita Reviewer")
    page.locator("nav a[data-nav=audit]").click()
    audit = page.get_by_test_id("audit-table")
    expect(audit).to_contain_text("Member Joined")
    expect(audit).to_contain_text("Rule Created")
    expect(audit).to_contain_text("Ada Owner")

    # API key: shown once.
    page.locator("nav a[data-nav=settings]").click()
    page.get_by_test_id("new-key").click()
    page.locator("#m-name").fill("ERP import")
    page.get_by_test_id("modal-confirm").click()
    assert page.get_by_test_id("new-key-value").input_value().startswith("dm_")
    page.get_by_test_id("modal-confirm").click()
    expect(page.get_by_test_id("keys-table")).to_contain_text("ERP import")

    # Sign out, then back in.
    page.get_by_test_id("sign-out").click()
    expect(page.get_by_test_id("login-email")).to_be_visible()
    page.goto(f"{server}/#/documents")
    expect(page.get_by_test_id("login-email")).to_be_visible()  # protected pages need sign-in
    page.get_by_test_id("login-email").fill("ada@example.com")
    page.get_by_test_id("login-password").fill("wrong password")
    page.get_by_test_id("login-submit").click()
    expect(page.get_by_test_id("form-error")).to_contain_text("incorrect")
    page.get_by_test_id("login-password").fill(PASSWORD)
    page.get_by_test_id("login-submit").click()
    expect(page.get_by_role("heading", name="Documents")).to_be_visible()  # returns to where they were going

    assert errors == [], errors
    assert rita_errors == [], rita_errors


def test_phone_layout(server, browser):
    expect = sync_api.expect
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
    page = ctx.new_page()
    errors = watch_errors(page)
    page.goto(f"{server}/#/login")
    page.get_by_test_id("login-email").fill("ada@example.com")
    page.get_by_test_id("login-password").fill(PASSWORD)
    page.get_by_test_id("login-submit").click()
    expect(page.locator("#menu-toggle")).to_be_visible()
    expect(page.locator("nav a[data-nav=documents]")).not_to_be_in_viewport()
    page.locator("#menu-toggle").click()
    expect(page.locator("nav a[data-nav=documents]")).to_be_in_viewport()
    page.locator("nav a[data-nav=documents]").click()
    expect(page.get_by_role("heading", name="Documents")).to_be_visible()
    expect(page.locator("nav a[data-nav=documents]")).not_to_be_in_viewport()  # menu closes after navigating
    width = page.evaluate("document.documentElement.scrollWidth")
    assert width <= 392, f"page is wider than the phone screen: {width}px"
    ctx.close()
    assert errors == [], errors
