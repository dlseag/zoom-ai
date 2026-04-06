"""
Zoom Meeting Captions Reader

Uses Playwright to capture live captions from Zoom web client.
"""

import asyncio
from pathlib import Path
from typing import AsyncIterator, Optional, Callable
from dataclasses import dataclass
from datetime import datetime

from playwright.async_api import async_playwright, Browser, Page, BrowserContext
from loguru import logger


@dataclass
class CaptionEvent:
    """A caption event from the meeting."""
    text: str
    speaker: Optional[str] = None
    timestamp: datetime = None

    def __post_init__(self):
        if self.timestamp is None:
            self.timestamp = datetime.now()


class ZoomCaptionsReader:
    """
    Reads live captions from Zoom meeting via web client automation.

    Captions are extracted from the Zoom web client's DOM elements.
    """

    # CSS selectors for Zoom web client caption elements
    CAPTION_SELECTORS = [
        # Live captions - more specific selectors
        "[data-testid*='live-caption']",
        "[data-testid*='cc-text']",
        "[data-testid*='transcript-text']",
        # Web client specific
        ".captions-container .caption-line",
        ".live-transcription-text",
        ".closed-caption-text",
        "#captions .caption-text",
        "[aria-live='polite'][aria-label*='caption']",
        "[aria-live='polite'][aria-label*='transcript']",
        # General fallbacks
        "[class*='caption-text']",
        "[class*='transcript-text']",
    ]

    # Text to filter out (false positives)
    FILTER_WORDS = {
        "preview", "loading", "字幕", "subtitles", "cc",
        "closed caption", "live transcription", "enable",
        "disable", "show", "hide", "off", "on",
    }

    def __init__(
        self,
        meeting_id: str,
        meeting_password: Optional[str] = None,
        display_name: str = "AI Assistant",
        headless: bool = False,
        debug: bool = False,
    ):
        """
        Initialize the captions reader.

        Args:
            meeting_id: Zoom meeting ID.
            meeting_password: Optional meeting password.
            display_name: Display name for the participant.
            headless: Run browser in headless mode.
            debug: Enable debug logging.
        """
        self.meeting_id = meeting_id
        self.meeting_password = meeting_password
        self.display_name = display_name
        self.headless = headless
        self.debug = debug

        self._browser: Optional[Browser] = None
        self._context: Optional[BrowserContext] = None
        self._page: Optional[Page] = None
        self._is_running = False
        self._caption_task: Optional[asyncio.Task] = None

        # Callback for caption events
        self._on_caption: Optional[Callable[[CaptionEvent], None]] = None

    def on_caption(self, callback: Callable[[CaptionEvent], None]):
        """Register a callback for caption events."""
        self._on_caption = callback

    async def start(self):
        """Start the captions reader and join the meeting."""
        logger.info(f"Starting captions reader for meeting {self.meeting_id}")

        self._playwright = await async_playwright().start()

        # Use persistent profile so camera/settings are remembered
        profile_dir = Path("./data/browser_profile")
        profile_dir.mkdir(parents=True, exist_ok=True)

        # Launch with persistent context (preserves camera selection etc.)
        self._context = await self._playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=self.headless,
            args=[
                "--use-fake-ui-for-media-stream",
                "--enable-features=WebRTC-H264WithOpenH264FFmpeg",
            ],
            permissions=["camera", "microphone"],
            viewport={"width": 1280, "height": 720},
        )
        self._browser = None  # persistent context doesn't have separate browser

        self._page = await self._context.new_page()

        # Navigate to meeting
        await self._join_meeting()

        # Start caption monitoring
        self._is_running = True
        self._caption_task = asyncio.create_task(self._monitor_captions())

        logger.info("Captions reader started")

    async def stop(self):
        """Stop the captions reader."""
        logger.info("Stopping captions reader")

        self._is_running = False

        if self._caption_task:
            self._caption_task.cancel()
            try:
                await self._caption_task
            except asyncio.CancelledError:
                pass

        if self._page:
            try:
                await self._page.close()
            except Exception:
                pass
        if self._context:
            try:
                await self._context.close()
            except Exception:
                pass
        if self._browser:
            try:
                await self._browser.close()
            except Exception:
                pass
        if hasattr(self, '_playwright') and self._playwright:
            try:
                await self._playwright.stop()
            except Exception:
                pass

        logger.info("Captions reader stopped")

    async def _join_meeting(self):
        """Join the Zoom meeting via web client."""
        logger.info(f"Joining Zoom meeting: {self.meeting_id}")

        # Navigate to Zoom meeting URL
        meeting_url = f"https://zoom.us/wc/join/{self.meeting_id}"
        await self._page.goto(meeting_url, wait_until="domcontentloaded", timeout=60000)

        # Wait for page to fully render
        await asyncio.sleep(5)

        # Debug: log page title and URL
        title = await self._page.title()
        url = self._page.url
        logger.info(f"Page loaded: title='{title}', url='{url}'")

        # Debug: dump all visible input fields on the page
        try:
            inputs = await self._page.query_selector_all("input")
            for i, inp in enumerate(inputs):
                inp_type = await inp.get_attribute("type") or "?"
                inp_name = await inp.get_attribute("name") or "?"
                inp_id = await inp.get_attribute("id") or "?"
                inp_placeholder = await inp.get_attribute("placeholder") or "?"
                inp_aria = await inp.get_attribute("aria-label") or "?"
                is_visible = await inp.is_visible()
                logger.info(f"  input[{i}]: type={inp_type}, name={inp_name}, id={inp_id}, placeholder={inp_placeholder}, aria-label={inp_aria}, visible={is_visible}")
        except Exception as e:
            logger.warning(f"Failed to dump inputs: {e}")

        # Save debug screenshot
        try:
            await self._page.screenshot(path="./logs/zoom_join_page.png")
            logger.info("Debug screenshot saved to ./logs/zoom_join_page.png")
        except Exception:
            pass

        # ============================================================
        # Step 1: Fill Meeting Passcode (if the field exists)
        # ============================================================
        passcode_filled = False
        if self.meeting_password:
            try:
                # Try multiple selectors for the passcode/password field
                passcode_selectors = [
                    "input[type='password']",
                    "input[name='pass']",
                    "input[name='password']",
                    "input[id='input-for-pwd']",
                    "input[aria-label*='Passcode']",
                    "input[aria-label*='passcode']",
                    "input[aria-label*='Password']",
                    "input[placeholder*='passcode']",
                    "input[placeholder*='Passcode']",
                ]
                for sel in passcode_selectors:
                    try:
                        el = await self._page.wait_for_selector(sel, timeout=2000)
                        if el and await el.is_visible():
                            await el.fill("")  # Clear first
                            await el.fill(self.meeting_password)
                            logger.info(f"Filled passcode using selector: {sel}")
                            passcode_filled = True
                            await asyncio.sleep(0.5)
                            break
                    except Exception:
                        continue

                if not passcode_filled:
                    logger.warning("Could not find passcode input field")
            except Exception as e:
                logger.warning(f"Error filling passcode: {e}")

        # ============================================================
        # Step 2: Fill Your Name
        # ============================================================
        name_filled = False
        try:
            # Strategy A: Use Playwright's get_by_label (most reliable for accessible pages)
            try:
                name_loc = self._page.get_by_label("Your Name")
                if await name_loc.count() > 0:
                    await name_loc.fill(self.display_name)
                    logger.info("Filled name using get_by_label('Your Name')")
                    name_filled = True
                    await asyncio.sleep(0.5)
            except Exception:
                pass

            # Strategy B: Use Playwright's get_by_placeholder
            if not name_filled:
                try:
                    for placeholder_text in ["Your Name", "your name", "Name", "name", "名字", "姓名"]:
                        name_loc = self._page.get_by_placeholder(placeholder_text)
                        if await name_loc.count() > 0:
                            await name_loc.fill(self.display_name)
                            logger.info(f"Filled name using get_by_placeholder('{placeholder_text}')")
                            name_filled = True
                            await asyncio.sleep(0.5)
                            break
                except Exception:
                    pass

            # Strategy C: Find all visible text inputs, skip the passcode one, fill the other
            if not name_filled:
                try:
                    all_inputs = await self._page.query_selector_all("input")
                    text_inputs = []
                    for inp in all_inputs:
                        if not await inp.is_visible():
                            continue
                        inp_type = await inp.get_attribute("type") or "text"
                        if inp_type in ("text", ""):
                            text_inputs.append(inp)

                    if len(text_inputs) == 1:
                        # Only one visible text input = must be the name field
                        await text_inputs[0].fill(self.display_name)
                        logger.info("Filled name using single visible text input")
                        name_filled = True
                        await asyncio.sleep(0.5)
                    elif len(text_inputs) > 1:
                        # Multiple text inputs: fill the second one (first is likely passcode)
                        await text_inputs[-1].fill(self.display_name)
                        logger.info("Filled name using last visible text input")
                        name_filled = True
                        await asyncio.sleep(0.5)
                except Exception as e:
                    logger.debug(f"Strategy C failed: {e}")

            # Strategy D: CSS selector fallback
            if not name_filled:
                css_selectors = [
                    "input[id='input-for-name']",
                    "input[name='input-for-name']",
                    "input[name='uname']",
                    "input[name='un']",
                ]
                for sel in css_selectors:
                    try:
                        el = await self._page.wait_for_selector(sel, timeout=1500)
                        if el and await el.is_visible():
                            await el.fill(self.display_name)
                            logger.info(f"Filled name using CSS: {sel}")
                            name_filled = True
                            await asyncio.sleep(0.5)
                            break
                    except Exception:
                        continue

            if not name_filled:
                logger.error("Could NOT fill name field! Bot may not be able to join.")
                logger.error("Please manually type a name in the browser and click Join.")

        except Exception as e:
            logger.error(f"Error filling name: {e}")

        # ============================================================
        # Step 3: Click Join button
        # ============================================================
        await asyncio.sleep(1)
        join_clicked = False
        try:
            # Try Playwright text-based locator first
            join_loc = self._page.get_by_role("button", name="Join")
            if await join_loc.count() > 0:
                await join_loc.click()
                logger.info("Clicked Join button via get_by_role")
                join_clicked = True
        except Exception:
            pass

        if not join_clicked:
            join_btn_patterns = [
                "button:has-text('Join')",
                "button:has-text('加入')",
                "button[type='submit']",
                "#joinBtn",
            ]
            for pattern in join_btn_patterns:
                try:
                    await self._page.click(pattern, timeout=3000)
                    logger.info(f"Clicked join button: {pattern}")
                    join_clicked = True
                    break
                except Exception:
                    continue

        if not join_clicked:
            logger.error("Could not click Join button! Please click it manually.")

        # Wait for meeting to load
        logger.info("Waiting for meeting to load...")
        await asyncio.sleep(8)

        # Save post-join screenshot
        try:
            await self._page.screenshot(path="./logs/zoom_after_join.png")
            logger.info("Post-join screenshot saved to ./logs/zoom_after_join.png")
        except Exception:
            pass

        # Enable live captions
        await self._enable_captions()

    async def _enable_captions(self):
        """Enable live captions in the meeting."""
        logger.info("Enabling live captions")

        try:
            # Look for CC button or settings menu
            await asyncio.sleep(3)

            # Try clicking caption toggle buttons
            cc_selectors = [
                "button[aria-label*='closed caption']",
                "button[aria-label*='CC']",
                "button[title*='caption']",
                "[data-testid*='cc']",
                "[data-testid*='caption']",
            ]

            for selector in cc_selectors:
                try:
                    element = await self._page.query_selector(selector)
                    if element:
                        await element.click()
                        logger.info("Enabled live captions via button")
                        return
                except Exception:
                    continue

            # Alternative: open settings and enable captions
            logger.info("Could not find CC button, captions may need manual enablement")

        except Exception as e:
            logger.warning(f"Could not enable captions automatically: {e}")

    async def _monitor_captions(self):
        """Monitor the page for caption updates."""
        logger.info("Monitoring captions")

        last_caption = ""
        caption_count = 0

        while self._is_running:
            try:
                # Try each selector
                for selector in self.CAPTION_SELECTORS:
                    elements = await self._page.query_selector_all(selector)

                    for element in elements:
                        text = await element.inner_text()

                        if not text or not text.strip():
                            continue

                        text = text.strip()

                        # Skip if same as last
                        if text == last_caption:
                            continue

                        # Filter out common false positives
                        text_lower = text.lower()
                        if any(word in text_lower for word in self.FILTER_WORDS):
                            if self.debug:
                                logger.debug(f"Filtered: {text}")
                            continue

                        # Skip very short text (likely noise)
                        if len(text) < 3:
                            if self.debug:
                                logger.debug(f"Too short: {text}")
                            continue

                        # Skip if looks like UI element (contains mostly symbols)
                        if sum(c.isalnum() or c.isspace() for c in text) / len(text) < 0.5:
                            if self.debug:
                                logger.debug(f"Too many symbols: {text}")
                            continue

                        # Valid caption found
                        last_caption = text
                        caption_count += 1

                        # Extract speaker name if available
                        speaker = await self._extract_speaker(element)

                        event = CaptionEvent(text=text, speaker=speaker)
                        logger.info(f"[{caption_count}] Caption: [{speaker or 'Unknown'}] {text}")

                        # Trigger callback
                        if self._on_caption:
                            self._on_caption(event)

                # Wait before next check
                await asyncio.sleep(0.5)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error monitoring captions: {e}")
                await asyncio.sleep(1)

    async def _extract_speaker(self, element) -> Optional[str]:
        """Extract speaker name from caption element."""
        try:
            # Look for speaker name in nearby elements or attributes
            parent = await element.query_selector("..")

            if parent:
                # Check for speaker label
                speaker_selectors = [
                    "[class*='speaker-name']",
                    "[class*='participant-name']",
                    "[data-speaker]",
                ]

                for selector in speaker_selectors:
                    speaker_elem = await parent.query_selector(selector)
                    if speaker_elem:
                        return await speaker_elem.inner_text()

        except Exception:
            pass

        return None

    async def read_captions_for_duration(self, duration: float) -> list[CaptionEvent]:
        """
        Read captions for a specific duration.

        Args:
            duration: Duration in seconds.

        Returns:
            List of caption events.
        """
        captions = []

        def collect_caption(event: CaptionEvent):
            captions.append(event)

        self.on_caption(collect_caption)
        await asyncio.sleep(duration)
        self.on_caption(None)

        return captions


class CaptionsLogger:
    """Simple logger for captions to file or console."""

    def __init__(self, output_file: Optional[str] = None):
        """
        Initialize captions logger.

        Args:
            output_file: Optional file path to log captions.
        """
        self.output_file = output_file
        self._captions: list[CaptionEvent] = []

    def on_caption(self, event: CaptionEvent):
        """Handle a caption event."""
        self._captions.append(event)

        timestamp = event.timestamp.strftime("%H:%M:%S")
        log_line = f"[{timestamp}] [{event.speaker or 'Unknown'}] {event.text}"

        # Print to console
        print(log_line)

        # Write to file if configured
        if self.output_file:
            with open(self.output_file, "a", encoding="utf-8") as f:
                f.write(log_line + "\n")

    def get_all_captions(self) -> list[CaptionEvent]:
        """Get all collected captions."""
        return self._captions

    def clear(self):
        """Clear collected captions."""
        self._captions.clear()


async def test_captions_reader():
    """Test the captions reader."""
    reader = ZoomCaptionsReader(
        meeting_id="123456789",
        display_name="Test Caption Reader",
        headless=False,
    )

    logger = CaptionsLogger(output_file="captions.txt")
    reader.on_caption(logger.on_caption)

    try:
        await reader.start()

        # Run for 5 minutes
        await asyncio.sleep(300)

    except KeyboardInterrupt:
        pass
    finally:
        await reader.stop()

    print(f"\nCollected {len(logger.get_all_captions())} captions")
