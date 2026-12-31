"""Render the real settings resource in Chromium with a local, simulated MCP Apps host."""

import argparse
import asyncio
import html
import json
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory


BRIDGE = Path(__file__).resolve().parents[1] / "antigravity-settings"
HELPERS = runpy.run_path(str(BRIDGE / "test_settings.py"))
HOST = """<!doctype html><meta charset="utf-8"><title>pending</title>
<iframe id="card"></iframe><script>
const frame = document.querySelector('iframe');
const fixture = FIXTURE_JSON;
let reviews = 0, reads = 0, switchReviews = 0, managers = 0;
const workbuddy = 'workbuddy_auto_generate' in fixture;
window.addEventListener('message', e => {
  if (e.source !== frame.contentWindow || e.data.jsonrpc !== '2.0') return;
  const {id, method, params} = e.data;
  let result;
  if (method === 'ui/initialize') result = {hostContext:{theme:'light'}};
  else if (method === 'tools/call' && params.name === 'read_image_settings') {
    reads++; result = {content: [], _meta:{settingsView:fixture}};
  } else if (method === 'tools/call' && params.name === 'review_image_settings') {
    const settings = params.arguments.settings;
    if ('open_reservations' in settings) {
      if (Object.keys(settings).length !== 1 || settings.open_reservations !== true)
        throw Error('unexpected reservation request');
      managers++;
      result = {content:[], structuredContent:{opened:true}};
    } else if ('workbuddy_auto_generate' in settings) {
      if (!workbuddy || Object.keys(settings).length !== 1 || settings.workbuddy_auto_generate !== true)
        throw Error('unexpected switch request');
      switchReviews++;
      fixture.workbuddy_auto_generate = switchReviews === 2;
      result = {content:[], structuredContent:{saved:fixture.workbuddy_auto_generate}};
    } else {
      if (settings.client.daily_calls !== 2) throw Error('wrong draft');
      reviews++; result = {content:[], structuredContent:{saved:false}};
    }
  } else return;
  frame.contentWindow.postMessage({jsonrpc:'2.0', id, result}, '*');
});
frame.srcdoc = CARD_JSON;
let edited = false, switchClicks = 0, requested = false;
const check = setInterval(() => {
  const doc = frame.contentDocument;
  const get = id => doc.getElementById(id);
  if (!reads || !get('status')?.textContent.includes('已读取本机设置') && !edited && !switchClicks && !requested) return;
  if (get('shared-daily_usd').value !== '1' || !get('dirs').value.includes('参考 图片')) return;
  if (get('workbuddy-approval').hidden === workbuddy) return;
  if (workbuddy && !get('fields').disabled && switchClicks < 2) {
    if (get('auto-generate').checked || !get('save').disabled) throw Error('cancel changed form');
    switchClicks++;
    get('auto-generate').click();
    return;
  }
  if (workbuddy && (!get('auto-generate').checked || switchReviews !== 2)) return;
  const preview = doc.documentElement.dataset.mode === 'preview';
  if (preview && get('fields').disabled && get('save').disabled && reviews === 0
      && get('reservations').disabled && managers === 0) {
    document.title='passed-preview'; clearInterval(check);
  } else if (!preview && !requested && !get('fields').disabled) {
    requested = true;
    get('reservations').click();
  } else if (!preview && !edited && !get('fields').disabled) {
    if (managers !== 1 || !get('status').textContent.includes('本机预占管理窗口')) return;
    edited = true;
    get('client-daily_calls').value = '2';
    get('client-daily_calls').dispatchEvent(new Event('input', {bubbles:true}));
    get('save').click();
  } else if (edited && reviews === 1 && get('status').textContent.includes('已取消')
             && get('client-daily_calls').value === '2' && !get('save').disabled) {
    document.title='passed-edit'; clearInterval(check);
  }
}, 25);
</script>"""


async def check(browser):
    apps = {"io.modelcontextprotocol/ui": {"mimeTypes": [HELPERS["MIME"]]}}
    fixture = {**HELPERS["FIXTURE"], "paths": dict(HELPERS["FIXTURE"]["paths"], read_dirs=["C:/参考 图片"])}
    for surface, expected in (("quick-preview", "preview"), ("quick", "edit"), ("workbuddy", "edit"),
                              ("antigravity", "edit")):
        extensions = HELPERS["EXTENSIONS"] if surface == "antigravity" else apps
        async with HELPERS["client"](extensions, surface=surface) as session:
            card = (await session.read_resource(HELPERS["URI"])).contents[0].text
        with TemporaryDirectory(prefix="quick-card-") as temp:
            test = Path(temp) / "host.html"
            view = {**fixture, "workbuddy_auto_generate": False} if surface == "workbuddy" else fixture
            page = HOST.replace("FIXTURE_JSON", json.dumps(view))
            test.write_text(page.replace("CARD_JSON", json.dumps(card).replace("<", r"\u003c")), encoding="utf-8")
            proc = subprocess.run([str(browser), "--headless", "--disable-background-networking",
                                   "--disable-sync", "--no-first-run", "--disable-extensions",
                                   f"--user-data-dir={temp}/profile", "--virtual-time-budget=12000",
                                   "--dump-dom", test.as_uri()], capture_output=True, timeout=45)
            if proc.returncode or f"<title>passed-{expected}</title>" not in html.unescape(proc.stdout.decode("utf-8")):
                raise RuntimeError(f"{surface}: the browser did not complete the fixture")
        print(f"{surface}: browser checks passed (simulated host)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("browser", type=Path, help="Installed Chromium-based browser executable")
    asyncio.run(check(parser.parse_args().browser))
