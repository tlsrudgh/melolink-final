const queueData = JSON.parse(document.getElementById("preview-data").textContent);
const queue = queueData.plan.order.map(id => queueData.tracks[id]);
const queueList = document.getElementById("queue-list");
const queueToggle = document.getElementById("queue-toggle");
for (const song of queue) {
  const row = document.createElement("li");
  row.textContent = song.name;
  queueList.append(row);
}
function revealCurrent() {
  const row = queueList.children[selectedTrack];
  if (!row || queueList.hidden) return;
  const offset = row.getBoundingClientRect().top - queueList.getBoundingClientRect().top;
  if (offset < 0 || offset + row.offsetHeight > queueList.clientHeight) queueList.scrollTop += offset;
}
queueToggle.onclick = () => {
  queueList.hidden = !queueList.hidden;
  queueToggle.setAttribute("aria-expanded", String(!queueList.hidden));
  queueToggle.textContent = queueList.hidden ? "재생목록 보기" : "재생목록 닫기";
  revealCurrent();
};
let selectedTrack = -1;
let startFraction = 0;
let scrubbing = false;
let wheelTimer;
const seekBar = document.getElementById("progress");
const timeLabel = t => Math.floor(t / 60) + ":" + String(Math.floor(t % 60)).padStart(2, "0");
function showPosition(position, duration) {
  seekBar.value = duration ? position / duration : 0;
  const time = timeLabel(position) + " / " + timeLabel(duration);
  document.getElementById("clock").textContent = time;
  seekBar.setAttribute("aria-valuetext", time);
}
function previewSeek() {
  scrubbing = true;
  const duration = queue[selectedTrack].duration;
  showPosition(Number(seekBar.value) * duration, duration);
}
function commitSeek() {
  clearTimeout(wheelTimer);
  scrubbing = false;
  const fraction = Number(seekBar.value);
  const stop = document.getElementById("stop");
  const paused = document.getElementById("pause").textContent === "계속 재생";
  const playing = !stop.disabled && !paused;
  document.getElementById("ab-stop")?.click();
  if (!stop.disabled) stop.click();
  startFraction = fraction;
  showPosition(fraction * queue[selectedTrack].duration, queue[selectedTrack].duration);
  document.getElementById("status").textContent = paused ? "일시정지" : "재생 준비";
  if (playing) document.getElementById("controls").requestSubmit();
}
seekBar.oninput = previewSeek;
seekBar.onchange = commitSeek;
seekBar.onpointerdown = () => { clearTimeout(wheelTimer); scrubbing = true; };
seekBar.onpointerup = () => { scrubbing = false; };
seekBar.onpointercancel = () => { scrubbing = false; };
function stepSeek(direction) {
  seekBar.value = Number(seekBar.value) + direction * 5 / queue[selectedTrack].duration;
  previewSeek();
}
seekBar.addEventListener("wheel", event => {
  event.preventDefault();
  stepSeek(Math.sign(event.deltaX || -event.deltaY));
  clearTimeout(wheelTimer);
  wheelTimer = setTimeout(commitSeek, 150);
}, {passive:false});
seekBar.onkeydown = event => {
  if (!["ArrowRight","ArrowLeft","ArrowUp","ArrowDown"].includes(event.key)) return;
  event.preventDefault();
  stepSeek(["ArrowRight","ArrowUp"].includes(event.key) ? 1 : -1);
  commitSeek();
};
function selectTrack(index) {
  if (selectedTrack === index) return;
  queueList.children[selectedTrack]?.removeAttribute("aria-current");
  selectedTrack = index;
  queueList.children[index].setAttribute("aria-current", "true");
  revealCurrent();
  clearTimeout(wheelTimer);
  scrubbing = false;
  startFraction = 0;
  const get = id => document.getElementById(id);
  const song = queue[index], art = get("art");
  art.hidden = true;
  art.onload = () => { art.hidden = false; };
  art.onerror = () => { art.hidden = true; };
  if (song.cover) art.src = song.cover;
  else art.removeAttribute("src");
  get("initial").textContent = Array.from(song.name)[0] || "♪";
  get("cover").style.setProperty("--h", (index * 103 + 155) % 360);
  get("title").textContent = song.name;
  get("next").textContent = queue[index+1] ? "다음 곡 · " + queue[index+1].name : "마지막 곡";
  get("prev-track").disabled = index === 0;
  get("next-track").disabled = index === queue.length - 1;
  get("progress").value = 0;
  const seconds = Math.floor(song.duration);
  get("clock").textContent = "0:00 / " + Math.floor(seconds/60) + ":" + String(seconds%60).padStart(2,"0");
}
function skipTrack(delta) {
  const index = selectedTrack + delta;
  if (!queue[index]) return;
  const stop = document.getElementById("stop");
  const playing = !stop.disabled && document.getElementById("pause").textContent !== "계속 재생";
  document.getElementById("ab-stop")?.click();
  if (!stop.disabled) stop.click();
  selectTrack(index);
  document.getElementById("status").textContent = "재생 준비";
  if (playing) document.getElementById("controls").requestSubmit();
}
document.getElementById("prev-track").onclick = () => skipTrack(-1);
document.getElementById("next-track").onclick = () => skipTrack(1);
selectTrack(0);

const byId = id => document.getElementById(id);
const statusText = byId("status");
let active;
let timer;
let controller;
const decoded = new Map();

const pause = byId("pause");
if (pause) pause.onclick = async () => {
  const context = active;
  if (!context) return;
  pause.disabled = true;
  try {
    if (context.state === "running") await context.suspend();
    else await context.resume();
  } finally {
    if (active === context) {
      pause.textContent = context.state === "running" ? "일시정지" : "계속 재생";
      pause.disabled = false;
    }
  }
};
function finish(message) {
  clearInterval(timer);
  controller?.abort();
  const context = active;
  active = null;
  if (context) context.close();
  byId("settings").disabled = byId("play").disabled = false;
  byId("stop").disabled = true;
  if (pause) {
    pause.disabled = true;
    pause.textContent = "일시정지";
  }
  statusText.textContent = message;
}
byId("stop").onclick = () => finish("재생을 정지했습니다.");
byId("controls").onsubmit = async event => {
  event.preventDefault();
  if (active) return;
  let context;
  try {
    context = new AudioContext();
    active = context;
    controller = new AbortController();
    byId("settings").disabled = byId("play").disabled = true;
    byId("stop").disabled = false;
    statusText.textContent = "음원을 읽는 중…";
    await context.resume();
    if (active !== context) return;
    const offset = selectedTrack;
    const { plan, tracks } = queueData;
    const slots = plan.order.slice(offset);
    const fades = plan.transitions.slice(offset).map(edge => edge.seconds);
    const names = slots.map(id => tracks[id].name);
    const fraction = startFraction;
    startFraction = 0;
    const starts = [];
    const ends = [];
    let mix;
    let nextIndex = 0;
    let loading = false;
    let failed = false;

    // Only prepare the successor once its predecessor has begun playing.
    async function prepareNext() {
      const i = nextIndex;
      loading = true;
      try {
        const id = slots[i];
        let buffer = decoded.get(id);
        if (!buffer) {
          const audio = await fetch(tracks[id].url, { signal: controller.signal });
          if (!audio.ok) throw new Error("음원을 불러올 수 없습니다.");
          const bytes = await audio.arrayBuffer();
          if (active !== context) return;
          buffer = await context.decodeAudioData(bytes);
          if (active !== context) return;
          decoded.set(id, buffer);
          if (decoded.size > 2) decoded.delete(decoded.keys().next().value);
        }
        if ([fades[i - 1], fades[i]].some(seconds => seconds >= buffer.duration)) {
          throw new Error("페이드 길이를 각 음원의 재생 시간보다 짧게 설정하세요.");
        }
        const source = context.createBufferSource();
        source.buffer = buffer;
        const now = context.currentTime;
        const start = i ? Math.max(now, ends[i - 1] - fades[i - 1]) : now;
        const bus = context.createGain();
        bus.connect(context.destination);
        if (mix) {
          const previous = mix;
          previous.disconnect();
          const overlap = ends[i - 1] - start;
          if (overlap > 0) {
            const gain = context.createGain();
            previous.connect(gain).connect(bus);
            gain.gain.setValueAtTime(1, start);
            gain.gain.linearRampToValueAtTime(0, ends[i - 1]);
            const incoming = context.createGain();
            source.connect(incoming);
            incoming.connect(bus);
            incoming.gain.setValueAtTime(0, start);
            incoming.gain.linearRampToValueAtTime(1, ends[i - 1]);
          } else {
            source.connect(bus);
          }
        } else {
          source.connect(bus);
        }
        source.onended = () => {
          source.disconnect();
          bus.disconnect();
          if (i === slots.length - 1 && active === context) finish("재생 완료");
        };
        mix = bus;
        const seek = i === 0 ? Math.min(buffer.duration - 1 / buffer.sampleRate, buffer.duration * fraction) : 0;
        starts.push(start - seek);
        ends.push(start - seek + buffer.duration);
        source.start(start, seek);
        nextIndex++;
      } catch (error) {
        failed = true;
        if (active === context) finish("재생 실패 · " + names[i] + " · " + error.message);
      } finally {
        loading = false;
      }
    }

    function tick() {
      if (active !== context || failed) return;
      const now = context.currentTime;
      const i = Math.max(0, starts.findLastIndex(start => start <= now));
      const duration = ends[i] - starts[i];
      const elapsed = Math.min(duration, Math.max(0, now - starts[i]));
      selectTrack(offset + i);
      if (!scrubbing) showPosition(elapsed, duration);
      if (context.state === "suspended") {
        statusText.textContent = "일시정지";
        return;
      }
      if (nextIndex < slots.length && !loading && i === nextIndex - 1) void prepareNext();
      statusText.textContent = now >= ends[i] && nextIndex < slots.length
        ? names[nextIndex] + " 버퍼링 중…"
        : i > 0 && now < ends[i - 1]
          ? names[i - 1] + " → " + names[i] + " 크로스페이드 중"
          : names[i] + " 재생 중";
    }
    await prepareNext();
    if (active !== context) return;
    if (pause) pause.disabled = false;
    tick();
    timer = setInterval(tick, 50);
  } catch (error) {
    if (active === context) finish("재생 실패 · " + error.message);
  }
};

if (comparison) {
  const get = id => document.getElementById(id);
  const {tracks: catalog} = JSON.parse(get("preview-data").textContent);
  let context, buffers, generation = 0, sources = [];
  function stop() {
    generation++;
    for (const source of sources) {
      source.onended = null;
      source.stop();
      source.disconnect();
    }
    sources = [];
    get("ab-stop").disabled = true;
    get("ab-status").textContent = "비교 정지";
  }
  async function audition(mode) {
    if (get("stop") && !get("stop").disabled) get("stop").click();
    stop();
    const ticket = generation;
    try {
      context ??= new AudioContext();
      await context.resume();
      if (ticket !== generation) return;
      get("ab-stop").disabled = false;
      get("ab-status").textContent = "비교 구간 준비 중…";
      buffers ??= Promise.all(comparison.pair.map(async id => {
        const response = await fetch(catalog[id].url);
        if (!response.ok) throw new Error("음원 로딩 실패");
        return context.decodeAudioData(await response.arrayBuffer());
      })).catch(error => { buffers = null; throw error; });
      const [left, right] = await buffers;
      if (ticket !== generation) return;
      const fade = comparison[mode];
      if (fade >= Math.min(left.duration, right.duration)) throw new Error("음원보다 전환 길이가 깁니다.");
      const span = Math.max(comparison.fixed ?? 0, comparison.recommended, comparison.adjusted ?? 0) + 3;
      const leftClip = Math.min(span, left.duration), rightClip = Math.min(span, right.duration);
      const start = context.currentTime + 0.04, end = start + leftClip, join = end - fade;
      for (const [i, buffer] of [left, right].entries()) {
        const source = context.createBufferSource(), gain = context.createGain();
        source.buffer = buffer;
        source.connect(gain);
        gain.connect(context.destination);
        gain.gain.setValueAtTime(i ? 0 : 1, join);
        gain.gain.linearRampToValueAtTime(i ? 1 : 0, end);
        source.start(i ? join : start, i ? 0 : left.duration - leftClip, i ? rightClip : leftClip);
        sources.push(source);
        if (i) source.onended = () => { stop(); get("ab-status").textContent = "비교 재생 완료"; };
      }
      const labels = comparison.labels ?? ["A · 고정", "B · 추천"];
      const label = mode === "adjusted" ? "C · 직접 조정" : labels[mode === "fixed" ? 0 : 1];
      get("ab-status").textContent = label + " " + fade + "초 재생 중";
    } catch (error) {
      if (ticket === generation) { stop(); get("ab-status").textContent = error.message; }
    }
  }
  if (get("ab-a")) get("ab-a").onclick = () => audition("fixed");
  get("ab-b").onclick = () => audition("recommended");
  if (get("ab-c")) get("ab-c").onclick = () => audition("adjusted");
  get("ab-stop").onclick = stop;
  get("controls")?.addEventListener("submit", stop, true);
  window.addEventListener("pagehide", () => { stop(); context?.close(); }, {once: true});

}
