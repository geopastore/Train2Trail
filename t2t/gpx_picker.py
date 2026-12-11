"""A GPX picker that survives the phone's file picker dropping the connection.

Why not st.file_uploader: on phones, opening the system file picker sends the
browser tab to the background, the WebSocket to the Streamlit server can drop,
and a file chosen during the reconnect is silently lost, so people have to
pick it twice (streamlit/streamlit#11419, still open in 1.68).

This picker reads the file in the browser first (no network needed), then
sends its text to Python and keeps re-sending until Python confirms the file
id, so a dropped connection only delays the upload instead of losing it.
"""

from __future__ import annotations

import streamlit as st

KEY = "gpx_picker"
STORE = "gpx_file"          # {"id", "name", "data": bytes} once received
MAX_BYTES = 50 * 1024 * 1024

_HTML = """
<div class="box">
  <input type="file" class="inp" />
  <button type="button" class="pick">📂 Choose a GPX file</button>
  <div class="hint">or drop it here</div>
  <div class="status"></div>
</div>
"""

_CSS = """
.box { border: 1.5px dashed #b9c2cf; border-radius: 12px; padding: 14px 12px;
       text-align: center; background: rgba(255,255,255,.75);
       font-family: "Source Sans Pro", "Source Sans 3", sans-serif; }
.box.over { border-color: #fe7600; background: #fff4ea; }
.inp { display: none; }
.pick { width: 100%; min-height: 44px; border: 0; border-radius: 10px;
        background: #0b2545; color: #fff; font-size: 1rem; font-weight: 600;
        cursor: pointer; }
.pick:active { transform: scale(.98); }
.hint { color: #6b7685; font-size: .8rem; margin-top: 6px; }
.status { color: #0b2545; font-size: .85rem; margin-top: 6px; min-height: 1em; }
"""

_JS = """
export default function (component) {
  const { setStateValue, parentElement, data } = component;
  const box = parentElement.querySelector('.box');
  const input = parentElement.querySelector('.inp');
  const pick = parentElement.querySelector('.pick');
  const status = parentElement.querySelector('.status');
  const S = (window.__t2tGpx = window.__t2tGpx || { pending: null, tries: 0 });

  // Python echoes the id of the last file it received: stop re-sending.
  if (S.pending && data && data.ack === S.pending.id) {
    S.pending = null;
    status.textContent = '';
  }

  const send = () => {
    if (!S.pending) return;
    S.tries += 1;
    status.textContent = S.tries > 1 ? 'Sending ' + S.pending.name + ' again…'
                                     : 'Sending ' + S.pending.name + '…';
    setStateValue('file', { ...S.pending, attempt: S.tries });
  };

  const load = (file) => {
    if (!file) return;
    if (file.size > data.max_bytes) {
      status.textContent = 'This file is too large.';
      return;
    }
    status.textContent = 'Reading ' + file.name + '…';
    const reader = new FileReader();
    reader.onload = () => {
      S.pending = { id: Date.now() + '-' + file.size, name: file.name, text: reader.result };
      S.tries = 0;
      send();
    };
    reader.onerror = () => { status.textContent = 'Could not read this file. Try again.'; };
    reader.readAsText(file);
  };

  pick.onclick = () => input.click();
  input.onchange = () => { load(input.files && input.files[0]); input.value = ''; };
  box.ondragover = (e) => { e.preventDefault(); box.classList.add('over'); };
  box.ondragleave = () => box.classList.remove('over');
  box.ondrop = (e) => {
    e.preventDefault(); box.classList.remove('over');
    load(e.dataTransfer && e.dataTransfer.files[0]);
  };

  // Keep trying until Python confirms: after returning from the phone's file
  // picker the connection may still be reconnecting.
  if (S.timer) clearInterval(S.timer);
  S.timer = setInterval(() => { if (S.pending && !document.hidden) send(); }, 3000);
  if (S.onVis) document.removeEventListener('visibilitychange', S.onVis);
  S.onVis = () => { if (!document.hidden && S.pending) setTimeout(send, 500); };
  document.addEventListener('visibilitychange', S.onVis);
  if (S.pending) status.textContent = 'Sending ' + S.pending.name + '…';
}
"""

_component = st.components.v2.component("t2t_gpx_picker", html=_HTML, css=_CSS, js=_JS)


class PickedFile:
    """The bits of st.file_uploader's UploadedFile that the app uses."""

    def __init__(self, name: str, data: bytes):
        self.name = name
        self._data = data

    def getvalue(self) -> bytes:
        return self._data


def _received():
    """Runs before the rerun when the browser sends a file."""
    state = st.session_state.get(KEY) or {}
    f = state.get("file") if hasattr(state, "get") else getattr(state, "file", None)
    if not f or not f.get("id"):
        return
    if (st.session_state.get(STORE) or {}).get("id") == f["id"]:
        return                                   # a re-send we already have
    text = f.get("text") or ""
    st.session_state[STORE] = {"id": f["id"], "name": f.get("name") or "route.gpx",
                               "data": text.encode("utf-8")}


def gpx_picker() -> PickedFile | None:
    """Show the picker; return the last file received, or None."""
    got = st.session_state.get(STORE)
    _component(key=KEY, data={"ack": got["id"] if got else None, "max_bytes": MAX_BYTES},
               on_file_change=_received)
    if not got:
        return None
    return PickedFile(got["name"], got["data"])


def clear():
    st.session_state.pop(STORE, None)


def current() -> PickedFile | None:
    """The last file received, without showing the picker."""
    got = st.session_state.get(STORE)
    return PickedFile(got["name"], got["data"]) if got else None
