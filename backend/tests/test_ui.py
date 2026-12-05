"""Browser tests: the real web client in real Chromium against the real API and PostgreSQL."""
import unittest

from playwright.sync_api import expect, sync_playwright

from tests.helpers import STAFF_CODE
from tests.uiharness import Stack


class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = Stack().start()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.stack.stop()

    viewport = {"width": 1100, "height": 800}

    def setUp(self):
        self.stack.reset()
        self.ctx = self.browser.new_context(viewport=self.viewport)
        self.page = self.stack.new_page(self.ctx)
        self.errors = []
        self.page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        self.dialogs = []
        self.page.on("dialog", lambda d: (self.dialogs.append(d.message), d.dismiss()))

    def tearDown(self):
        self.ctx.close()

    # helpers
    def open(self):
        self.page.goto(self.stack.web + "/index.html")

    def register(self, name, email, staff=False):
        p = self.page
        p.click("#tab-register")
        p.fill("#r-name", name); p.fill("#r-email", email); p.fill("#r-pass", "river-lantern-sunrise")
        if staff:
            p.check("#r-staff"); p.fill("#r-code", STAFF_CODE)
        p.click("#form-register button[type=submit]")
        p.wait_for_selector("#view-app:not([hidden])")

    def file_request(self, title="Broken street light"):
        p = self.page
        p.click("#new-wrap summary")
        p.select_option("#n-cat", "Street light repair")
        p.fill("#n-title", title)
        p.fill("#n-desc", "The light near the corner has been off for a week.")
        p.fill("#n-loc", "Rizal St. corner Mabini St.")
        p.click("#form-new button[type=submit]")
        p.wait_for_selector(f".item >> text={title}")

    def test_UI01_citizen_registers_and_sees_weather(self):
        self.open(); self.register("Ana Reyes", "ana@example.com")
        self.assertIn("Ana Reyes (citizen)", self.page.text_content("#who-name"))
        self.page.wait_for_selector("#weather:not([hidden])")
        self.assertIn("Light rain", self.page.text_content("#weather"))
        self.assertIn("No requests", self.page.text_content("#list"))

    def test_UI02_citizen_files_a_request_and_it_is_listed(self):
        self.open(); self.register("Ana Reyes", "ana@example.com"); self.file_request()
        self.assertIn("Submitted", self.page.text_content(".item .badge"))
        self.assertFalse(self.page.is_visible("#staff-box"))

    def test_UI03_staff_updates_status_and_citizen_sees_the_timeline(self):
        self.open(); self.register("Ana Reyes", "ana@example.com"); self.file_request()
        self.page.click("#logout")
        self.register("Staff Person", "staff@example.com", staff=True)
        self.page.wait_for_selector("#stats .stat")
        self.assertIn("Total", self.page.text_content("#stats"))
        self.page.click(".item")
        self.page.wait_for_selector("#u-status")
        self.page.select_option("#u-status", "in_progress")
        self.page.fill("#u-note", "Crew scheduled for Friday")
        self.page.click("#detail form button[type=submit]")
        self.page.wait_for_selector("#detail .badge.s-in_progress")
        self.page.click("#close"); self.page.click("#logout")
        self.page.click("#tab-login"); self.page.fill("#l-email", "ana@example.com"); self.page.fill("#l-pass", "river-lantern-sunrise")
        self.page.click("#form-login button[type=submit]")
        self.page.wait_for_selector(".item")
        self.page.click(".item")
        self.page.wait_for_selector(".timeline")
        text = self.page.text_content("#detail")
        self.assertIn("In progress", text); self.assertIn("Crew scheduled for Friday", text)
        self.assertNotIn("null", text)

    def test_UI04_hostile_text_is_shown_as_text_and_never_runs(self):
        self.open(); self.register("Ana Reyes", "ana@example.com")
        evil = "<img src=x onerror=alert(1)>"
        self.file_request(evil)
        self.page.click(".item"); self.page.wait_for_selector("#detail h2")
        self.assertEqual(self.page.locator("#list img, #detail img").count(), 0)
        self.assertIn(evil, self.page.text_content("#detail h2"))
        self.assertEqual(self.dialogs, [])

    def test_UI05_wrong_password_shows_a_clear_error(self):
        self.open(); self.register("Ana Reyes", "ana@example.com")
        self.page.click("#logout")
        self.page.fill("#l-email", "ana@example.com"); self.page.fill("#l-pass", "wrong-pass-phrase-1234")
        self.page.click("#form-login button[type=submit]")
        self.page.wait_for_selector("#msg.err")
        self.assertIn("Wrong e-mail or password", self.page.text_content("#msg"))

    def test_UI06_logout_clears_the_session(self):
        self.open(); self.register("Ana Reyes", "ana@example.com")
        self.assertTrue(self.page.evaluate("() => !!sessionStorage.getItem('brh_token')"))
        self.page.click("#logout")
        self.assertFalse(self.page.evaluate("() => !!sessionStorage.getItem('brh_token')"))
        self.page.reload(); self.page.wait_for_selector("#view-auth:not([hidden])")

    def test_UI07_session_survives_a_reload(self):
        self.open(); self.register("Ana Reyes", "ana@example.com")
        self.page.reload(); self.page.wait_for_selector("#view-app:not([hidden])")
        self.assertIn("Ana Reyes", self.page.text_content("#who-name"))

    def test_UI08_staff_can_filter_and_search(self):
        self.open(); self.register("Ana Reyes", "ana@example.com")
        self.file_request("Broken street light"); self.file_request("Garbage not collected")
        self.page.click("#logout"); self.register("Staff Person", "staff@example.com", staff=True)
        self.page.wait_for_selector(".item")
        self.page.fill("#f-q", "garbage")
        expect(self.page.locator(".item")).to_have_count(1)
        self.assertIn("Garbage", self.page.text_content(".item"))
        self.page.fill("#f-q", ""); self.page.select_option("#f-status", "resolved")
        self.page.wait_for_selector(".empty")

    def test_UI09_no_console_errors_and_csp_is_present(self):
        self.open(); self.register("Ana Reyes", "ana@example.com"); self.file_request()
        csp = self.page.get_attribute("meta[http-equiv='Content-Security-Policy']", "content")
        self.assertIn("script-src 'self'", csp); self.assertIn("object-src 'none'", csp)
        self.assertEqual(self.errors, [])


class PhoneTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stack = Stack().start()
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.browser.close(); cls.pw.stop(); cls.stack.stop()

    def test_UI10_phone_layout_no_sideways_scroll_and_detail_fills_screen(self):
        self.stack.reset()
        ctx = self.browser.new_context(viewport={"width": 390, "height": 780}, is_mobile=True, has_touch=True)
        page = self.stack.new_page(ctx)
        page.goto(self.stack.web + "/index.html")
        page.click("#tab-register"); page.fill("#r-name", "Ana Reyes"); page.fill("#r-email", "ana@example.com")
        page.fill("#r-pass", "river-lantern-sunrise"); page.click("#form-register button[type=submit]")
        page.wait_for_selector("#view-app:not([hidden])")
        page.click("#new-wrap summary")
        page.select_option("#n-cat", "Flooding or drainage"); page.fill("#n-title", "Canal overflow")
        page.fill("#n-desc", "Water is rising on the street after the rain."); page.fill("#n-loc", "Purok 3 canal")
        page.click("#form-new button[type=submit]"); page.wait_for_selector(".item")
        self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth"), 390)
        page.click(".item"); page.wait_for_selector("#detail:not([hidden])")
        box = page.evaluate("(() => { const r = document.getElementById('detail').getBoundingClientRect(); return [r.left, r.top, r.width]; })()")
        self.assertEqual((box[0], box[1], box[2]), (0, 0, 390))
        for sel in ["#close", ".item"]:
            self.assertGreaterEqual(page.evaluate("(s) => document.querySelector(s).getBoundingClientRect().height", sel), 44)
        ctx.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
