import { cancelFrame, cubicBezier, frame, mix } from "motion";
import { easing, expressions, transitionMs } from "./expressions.mjs";

const ease = cubicBezier(...easing);
const media = matchMedia("(prefers-reduced-motion: reduce)");
const eyes = [...document.querySelectorAll(".eye")];
const marks = [...document.querySelectorAll(".accent")];

let clip = expressions.neutral;
let clipName = "neutral";
let currentPose = clip[0][1];
let fromPose = currentPose;
let startedAt = performance.now();
let blending = false;
let running = false;
let requestedMotion = true;
let systemReducedMotion = false;

function paint(pose) {
  eyes.forEach((eye, index) => {
    const start = index * 6;
    eye.setAttribute("points", pose.slice(start, start + 6).map((value) => value.toFixed(2)).join(" "));
  });
  marks.forEach((mark, index) => mark.setAttribute("opacity", pose[12 + index] / 100));
  currentPose = pose;
}

function render({ timestamp }) {
  const elapsed = Math.max(0, timestamp - startedAt);
  const time = elapsed % clip[clip.length - 1][0];
  const toIndex = clip.findIndex(([ms]) => ms > time);
  const [fromMs, first] = clip[toIndex - 1];
  const [toMs, last] = clip[toIndex];
  const progress = ease((time - fromMs) / (toMs - fromMs));
  const pose = first.map((value, i) => mix(value, last[i], progress));
  blending = blending && elapsed < transitionMs;
  if (blending) {
    const amount = ease(elapsed / transitionMs);
    paint(pose.map((value, i) => mix(fromPose[i], value, amount)));
  } else {
    paint(pose);
  }
}

function setFace(name, play, reduced, snap = false) {
  if (!Object.prototype.hasOwnProperty.call(expressions, name)) name = "neutral";
  const next = expressions[name];
  requestedMotion = play;
  systemReducedMotion = reduced;
  const still = reduced || media.matches;
  const shouldRun = play && !still && !document.hidden;

  if (next !== clip || snap || (shouldRun && !running)) {
    fromPose = currentPose;
    clip = next;
    clipName = name;
    startedAt = performance.now();
    blending = !snap && !still;
  }
  if (snap || still) paint(clip[0][1]);
  if (shouldRun !== running) {
    if (shouldRun) frame.render(render, true);
    else cancelFrame(render);
    running = shouldRun;
  }
}

function syncPlayback() {
  setFace(clipName, requestedMotion, systemReducedMotion);
}

window.setDiguaFace = setFace;
if (media.addEventListener) media.addEventListener("change", syncPlayback);
else media.addListener(syncPlayback);
document.addEventListener("visibilitychange", syncPlayback);

// Opening the same asset in a browser exposes the full catalogue for review.
if (location.hostname !== "digua-face.invalid") {
  const select = document.querySelector("#expression");
  const play = document.querySelector("#autoplay");
  const names = Object.keys(expressions);
  const labels = {
    neutral: "待机", happy: "开心", laughing: "大笑", funny: "逗趣", sad: "难过", angry: "生气",
    crying: "流泪", loving: "喜欢", embarrassed: "害羞", surprised: "惊讶", shocked: "受惊",
    thinking: "思考", winking: "眨单眼", cool: "专注", relaxed: "放松", delicious: "满足",
    kissy: "飞吻", confident: "自信", sleepy: "困倦", silly: "搞怪", confused: "疑惑",
  };
  names.forEach((name) => select.add(new Option(`${labels[name] ?? name} · ${name}`, name)));
  if (names.includes(location.hash.slice(1))) select.value = location.hash.slice(1);
  document.documentElement.classList.add("preview");
  document.querySelector("#controls").hidden = false;

  let autoplay;
  function stop() {
    clearTimeout(autoplay);
    play.setAttribute("aria-pressed", "false");
    play.textContent = "连续播放";
  }
  function advance() {
    const frames = expressions[select.value];
    autoplay = setTimeout(() => {
      select.selectedIndex = (select.selectedIndex + 1) % names.length;
      setFace(select.value, true, false);
      advance();
    }, frames[frames.length - 1][0] + transitionMs);
  }
  select.addEventListener("change", () => {
    stop();
    setFace(select.value, true, false);
  });
  play.addEventListener("click", () => {
    if (play.getAttribute("aria-pressed") === "true") stop();
    else {
      play.setAttribute("aria-pressed", "true");
      play.textContent = "停止轮播";
      advance();
    }
  });
  setFace(select.value, true, false, true);
}
