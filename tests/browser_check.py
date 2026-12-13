"""Optional interactive check. Start tests/ui_fixture.py on 8512 first."""

import json
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def main():
    expect.set_options(timeout=20000)
    output = Path("tmp/browser")
    output.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(
            viewport={"width": 1366, "height": 900}, accept_downloads=True
        )
        page = context.new_page()
        page.set_default_timeout(18000)
        page.goto("http://127.0.0.1:8512")
        expect(page.get_by_role("heading", name="TalentScout", exact=True)).to_be_visible()
        expect(page.get_by_role("button", name="Research market", exact=True)).to_be_visible()
        page.screenshot(path=output / "landing.png")
        page.goto("http://127.0.0.1:8512")
        research = page.get_by_role("button", name="Research market", exact=True)
        intake = page.get_by_role("textbox", name="What role are you hiring for?")
        research.click()
        expect(page.get_by_text("Enter a role and location to begin.")).to_be_visible()
        intake.fill("Retry start")
        research.click()
        expect(page.get_by_text("Research could not start.", exact=False)).to_be_visible()
        expect(intake).to_have_value("Retry start")
        research.dblclick()
        expect(page.get_by_role("button", name="Fetch one page")).to_be_visible()
        page.get_by_role("button", name="Cancel", exact=True).click()
        page.get_by_text("Edit search", exact=True).click()
        expect(intake).to_have_value("Retry start")
        page.get_by_text("Engineer in Texas", exact=True).click()
        expect(intake).to_have_value("Engineer in Texas")
        intake.fill("Engineer, Texas")
        page.get_by_text("Review search plan before fetching", exact=True).click()
        research.click()
        answer = page.get_by_role("textbox", name="Your clarification")
        expect(answer).to_be_visible()
        url = page.url
        page.reload()
        expect(answer).to_be_visible()
        page.screenshot(path=output / "clarification.png")
        other = browser.new_context()
        outsider = other.new_page()
        outsider.goto(url)
        expect(
            outsider.get_by_role("textbox", name="What role are you hiring for?")
        ).to_be_visible()
        other.close()
        answer.fill("Mechanical engineer in Houston, Texas.")
        page.get_by_role("button", name="Continue", exact=True).click()
        approve = page.get_by_role("button", name="Approve plan", exact=True)
        expect(approve).to_be_visible()
        expect(page.get_by_text("Eligible titles", exact=True)).to_be_visible()
        expect(page.get_by_role("spinbutton")).to_be_visible()
        page.screenshot(path=output / "plan.png")
        approve.click()
        fetch = page.get_by_role("button", name="Fetch one page")
        expect(fetch).to_be_visible()
        page.screenshot(path=output / "approval.png")
        fetch.click()
        expect(page.get_by_text("Relevant postings", exact=False).first).to_be_visible()

        def capture(name):
            page.wait_for_timeout(600)
            if name in {"mobile-skills", "mobile-employers", "Research details"}:
                page.locator(".rank").last.scroll_into_view_if_needed()
            if name == "Evidence":
                page.get_by_role("combobox").last.scroll_into_view_if_needed()
            page.screenshot(path=output / (name + ".png"), full_page=True)
            assert page.evaluate(
                "document.documentElement.scrollWidth<=innerWidth && [...document.querySelectorAll('.rank span')].every(el=>el.scrollWidth<=el.clientWidth+1)"
            )
            assert page.locator(".rank").count() == 0 or page.locator(".rank").first.is_visible()
            body = page.locator("body").inner_text()
            assert all(x not in body for x in ("calls left", "skill.0", "ad-us-", "Traceback"))

        capture("brief")
        for tab, check in [
            ("Compensation", "Advertised pay"),
            ("Skills", "Skills in job descriptions"),
            ("Employers", "Hiring employers"),
            ("Evidence", "View supporting postings"),
            ("Research details", "Research coverage"),
        ]:
            page.get_by_text(tab, exact=True).first.click()
            expect(page.get_by_text(check, exact=True)).to_be_visible()
            capture(tab)
            if tab == "Skills":
                count = page.locator(".rank").count()
                assert count == 10
                page.get_by_text("Show all ", exact=False).first.click()
                expect(page.get_by_text("Show top skills", exact=True)).to_be_visible()
                assert page.locator(".rank").count() > count
                page.get_by_text("Show top skills", exact=True).click()
                expect(page.locator(".rank")).to_have_count(10)
            if tab == "Evidence":
                page.get_by_role("combobox").last.press("ArrowDown")
                page.keyboard.press("ArrowDown")
                page.keyboard.press("Enter")
        payloads = {}
        for name in ["JSON", "Markdown"]:
            with page.expect_download() as download:
                page.get_by_text("Download " + name, exact=True).click()
            payloads[name] = Path(download.value.path()).read_text(encoding="utf-8")
        brief = json.loads(payloads["JSON"])
        assert brief["role"] == "Mechanical engineer" and len(brief["notes"]["searches"]) == 1
        assert brief["outlook"]["reason"] in payloads["Markdown"]
        assert brief["metrics"]["compensation"]["median"] == 33.5
        assert "33.50" in payloads["Markdown"]
        page.reload()
        expect(page.get_by_text("Relevant postings", exact=False).first).to_be_visible()
        for width in [1440, 1024, 390]:
            page.set_viewport_size({"width": width, "height": 844})
            capture(str(width))
        page.set_viewport_size({"width": 390, "height": 844})
        page.get_by_text("Employers", exact=True).first.click()
        expect(page.get_by_text("Hiring employers", exact=True)).to_be_visible()
        capture("mobile-employers")
        page.get_by_text("Skills", exact=True).first.click()
        expect(page.get_by_text("Skills in job descriptions", exact=True)).to_be_visible()
        expect(
            page.get_by_text("Computer aided engineering and finite element analysis", exact=True)
        ).to_be_visible()
        capture("mobile-skills")
        page.get_by_text("Download JSON", exact=True).scroll_into_view_if_needed()
        page.screenshot(path=output / "mobile-downloads.png")
        dimensions = page.evaluate("""() => ({
            width: innerWidth, content: document.documentElement.scrollWidth,
            clipped: [...document.querySelectorAll('button')].filter(b => b.getBoundingClientRect().right > innerWidth + 1)
                .map(b => [b.getAttribute('aria-label'),b.textContent,b.getBoundingClientRect().right,b.outerHTML.slice(0,250)])
        })""")
        assert dimensions["content"] <= dimensions["width"] and not dimensions["clipped"], (
            dimensions
        )
        restart = page.get_by_role("button", name="Start new research", exact=True)
        restart.click()
        expect(intake).to_be_visible()
        expect(page.get_by_label("Review search plan before fetching")).to_be_checked()
        page.screenshot(path=output / "mobile-intake.png")
        for prompt in ["Sparse request", "Provider failure", "Invalid search"]:
            intake.fill(prompt)
            review = page.get_by_label("Review search plan before fetching")
            if review.is_checked():
                page.get_by_text("Review search plan before fetching", exact=True).click()
            research.click()
            fetch.click()
            if prompt == "Sparse request":
                page.get_by_text("Compensation", exact=True).first.click()
                expect(
                    page.get_by_text("No postings disclosed pay", exact=False).first
                ).to_be_visible()
            else:
                expect(
                    page.get_by_role(
                        "heading",
                        name="Search interrupted"
                        if prompt == "Provider failure"
                        else "Review your search",
                    )
                ).to_be_visible()
            capture(prompt)
            if prompt == "Invalid search":
                page.get_by_text("Edit search", exact=True).click()
                expect(intake).to_have_value(prompt)
                break
            restart.click()
            expect(intake).to_be_visible()
        browser.close()
        print(
            "Desktop and mobile browser checks passed, including refresh isolation and both downloads."
        )


if __name__ == "__main__":
    main()
