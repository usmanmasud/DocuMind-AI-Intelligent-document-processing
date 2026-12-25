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
    env = dict(os.environ, DOCUMIND_DATA_DIR=str(data_dir), DOCUMIND_ENGINE="rules", DOCUMIND_API_KEY="")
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


def test_reviewer_workflow(server, browser, samples):
    expect = sync_api.expect
    page = browser.new_page()
    errors: list[str] = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("console", lambda m: m.type == "error" and errors.append(m.text))

    # Dashboard starts empty and shows the engine in use.
    page.goto(server)
    expect(page.get_by_test_id("engine-badge")).to_contain_text("Offline rules")
    expect(page.get_by_test_id("kpi-total")).to_have_text("0")

    # Upload the whole sample batch through the file picker and wait for processing.
    page.locator("nav a[data-nav=upload]").click()
    page.get_by_test_id("file-input").set_input_files(sorted(str(p) for p in samples.iterdir() if not p.name.startswith("scanned_")))
    rows = page.locator("#batch [data-testid=doc-row]")
    expect(rows).to_have_count(10, timeout=20000)
    expect(page.locator("#batch .spinner")).to_have_count(0, timeout=30000)

    # Dashboard reflects the batch.
    page.locator("nav a[data-nav=dashboard]").click()
    expect(page.get_by_test_id("kpi-total")).to_have_text("10")
    expect(page.get_by_test_id("kpi-review")).to_have_text("1")

    # Filter the document list.
    page.locator("nav a[data-nav=documents]").click()
    page.locator("select[name=doc_type]").select_option("invoice")
    expect(page.get_by_test_id("doc-row")).to_have_count(3)
    page.get_by_test_id("search").fill("Okafor")
    page.get_by_role("button", name="Filter").click()
    page.locator("select[name=doc_type]").select_option("")
    expect(page.get_by_test_id("doc-row")).to_have_count(1)

    # Open the invoice that failed validation and fix it.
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
    expect(page.locator("#f-total")).to_have_value("1944")

    page.get_by_test_id("approve").click()
    expect(page.get_by_test_id("status-badge").first).to_have_text("Approved")

    # Reject the receipt (prompt asks for a reason).
    page.locator("nav a[data-nav=documents]").click()
    page.locator("[data-testid=doc-row][data-filename='receipt_officemart.txt'] a").click()
    page.once("dialog", lambda d: d.accept("Personal expense"))
    page.get_by_test_id("reject").click()
    expect(page.get_by_test_id("status-badge").first).to_have_text("Rejected")

    # Compare two contract versions.
    page.locator("nav a[data-nav=compare]").click()
    page.get_by_test_id("cmp-a").select_option(label="contract_msa_v1.pdf (Contract)")
    page.get_by_test_id("cmp-b").select_option(label="contract_msa_v2.pdf (Contract)")
    page.get_by_test_id("cmp-run").click()
    expect(page.get_by_test_id("fields-changed")).not_to_have_text("0")
    expect(page.get_by_test_id("field-diffs")).to_contain_text("Delaware")

    # Match an invoice against its purchase order.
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

    # Queues and audit log.
    page.locator("nav a[data-nav=queues]").click()
    expect(page.get_by_test_id("queue-link").first).to_be_visible()
    page.locator("nav a[data-nav=audit]").click()
    expect(page.get_by_test_id("audit-table")).to_contain_text("Approved")
    expect(page.get_by_test_id("audit-table")).to_contain_text("Rule Created")

    assert errors == [], errors
