"use strict";
// Talking to agentd: microphone, finding where a sentence ends, speech to text
// (done by the local runtime, so the sound stays on this computer) and spoken replies.

const Voice = (() => {
  const RATE = 16000;
  const BLOCK_MS = 32;
  const END_MS = 850;          // this much silence ends a sentence
  const MIN_SPEECH_MS = 200;   // shorter sounds are clicks and coughs
  const MAX_MS = 45000;

  const OVER_MS = 2600;        // while agentd talks there may be no silence, so what is heard is cut into pieces
  const ECHO_TAIL_MS = 700;    // its last words are still in the room for this long

  let mic = null;              // { stream, context, node }
  let spoken = { text: "", ended: 0 };  // what agentd is saying, or said last
  const talking = () => window.speechSynthesis.speaking || Date.now() - spoken.ended < ECHO_TAIL_MS;

  async function transcribe(samples) {
    const pcm = new Int16Array(samples.length);
    for (let i = 0; i < samples.length; i++) pcm[i] = Math.max(-1, Math.min(1, samples[i])) * 32767;
    const headers = { "Content-Type": "application/octet-stream" };
    if (TOKEN) headers.Authorization = `Bearer ${TOKEN}`;
    const language = encodeURIComponent(store.get("agentd.voice.language", ""));
    const response = await fetch(`/api/voice/transcribe?language=${language}`, { method: "POST", headers, body: pcm.buffer });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not turn that into text.");
    return data.text;
  }

  // Splits a stream of blocks into sentences by loudness, following the room's own noise level.
  // While agentd itself talks, a long stretch of sound is handed over in pieces (cut = true).
  function sentenceFinder(onSentence, onLevel, over = () => false) {
    let overlap = false;
    let noise = 0.004, speaking = false, quiet = 0, loud = 0, blocks = [];
    const before = [];         // a little sound from before the first word, so its start is not cut off
    return (block) => {
      let sum = 0;
      for (const v of block) sum += v * v;
      const level = Math.sqrt(sum / block.length);
      const threshold = Math.max(0.008, noise * 3);
      if (onLevel) onLevel(Math.min(1, level * 9), speaking);
      if (over()) overlap = true; else if (!speaking) overlap = false;
      if (!speaking) {
        before.push(block);
        if (before.length > 12) before.shift();
        if (level > threshold) {
          loud += BLOCK_MS;
          if (loud >= 64) { speaking = true; quiet = 0; blocks = before.splice(0); }
        } else { loud = 0; noise = noise * 0.95 + level * 0.05; }
        return;
      }
      blocks.push(block);
      if (level > threshold) { loud += BLOCK_MS; quiet = 0; } else quiet += BLOCK_MS;
      const cut = quiet < END_MS;
      if (cut && blocks.length * BLOCK_MS < (overlap ? OVER_MS : MAX_MS)) return;
      const said = blocks, enough = loud >= MIN_SPEECH_MS, during = overlap;
      speaking = false; overlap = false; loud = 0; quiet = 0; blocks = [];
      if (!enough) return;
      const samples = new Float32Array(said.length * said[0].length);
      said.forEach((b, i) => samples.set(b, i * b.length));
      onSentence(samples, { during, cut });
    };
  }

  const STOP_WORDS = ["stop", "cancel", "wait", "ruko", "bas"];
  const wordsOf = (text) => text.toLowerCase().replace(/[^\p{L}\p{M}\p{N}\s]/gu, "").split(/\s+/).filter(Boolean);

  // What the user said, without agentd's own words picked up from the speakers.
  // The longest opening that mostly follows what agentd was saying, in order, is its echo.
  function withoutEcho(heard, said) {
    const mine = wordsOf(said), raw = heard.trim().split(/\s+/), words = raw.map((w) => wordsOf(w).join(""));
    if (!mine.length || !words.length) return heard.trim();
    if (STOP_WORDS.includes(words[0]) && !mine.includes(words[0])) return raw[0];
    let row = new Array(mine.length + 1).fill(0), echo = 0, strange = 0;
    for (const [i, word] of words.entries()) {  // row = words so far found in order in what agentd said
      const next = [0];
      for (let j = 1; j <= mine.length; j++) next[j] = mine[j - 1] === word ? row[j - 1] + 1 : Math.max(row[j], next[j - 1]);
      row = next;
      strange = mine.includes(word) ? 0 : strange + 1;
      if (!strange && row[mine.length] >= 0.6 * (i + 1)) echo = i + 1;
      if (echo >= 3 && strange === 2) break;  // the user has started talking
    }
    const rest = raw.slice(echo);
    const last = words[words.length - 1];
    const judged = words.slice(echo >= 3 ? echo : 0);
    if (judged.filter((w) => mine.includes(w)).length * 2 >= judged.length)  // mostly its own words, misheard
      return STOP_WORDS.includes(last) && !mine.includes(last) ? raw[raw.length - 1] : "";
    if (echo && rest.length === 1 && !STOP_WORDS.includes(words[echo])) return "";  // one stray word is a misheard echo
    return rest.join(" ");
  }

  // Listens until stop() is called. onText gets each sentence as text.
  // Talking over a spoken answer silences it, and what was said counts.
  async function listen({ onText, onLevel, onThinking, onError }) {
    stop();
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    const context = new AudioContext({ sampleRate: RATE });
    const mine = { stream, context, node: null };
    mic = mine;
    await context.audioWorklet.addModule("mic-worklet.js");
    if (mic !== mine) { release(mine); return; }  // stopped while starting
    mine.node = new AudioWorkletNode(context, "agentd-mic");
    let begun = "", timer = 0;  // the first piece of something said over a spoken answer
    const deliver = (text) => { clearTimeout(timer); begun = ""; if (mic === mine && text) onText(text); };
    const feed = sentenceFinder(async (samples, { during, cut }) => {
      const saying = spoken.text;
      clearTimeout(timer);
      if (onThinking) onThinking(true);
      try {
        const text = await transcribe(samples);
        if (mic !== mine) return;
        const said = during ? withoutEcho(text, saying) : text;
        if (during && said) hush();
        const whole = `${begun} ${said}`.trim();
        if (during && cut && said && !isStop(whole)) {  // still talking: wait for the rest
          begun = whole;
          timer = setTimeout(() => deliver(begun), 3500);
        } else deliver(whole);
      } catch (error) { if (mic === mine && onError) onError(error); }
      finally { if (onThinking) onThinking(false); }
    }, onLevel, talking);
    mine.node.port.onmessage = (event) => { if (mic === mine) feed(event.data); };
    context.createMediaStreamSource(stream).connect(mine.node);
  }

  function release(m) {
    m.stream.getTracks().forEach((track) => track.stop());  // the microphone light goes off
    if (m.context.state !== "closed") m.context.close();
  }

  function stop() {
    const old = mic;
    mic = null;
    if (old) release(old);
  }

  // Reads an answer aloud with a voice installed on this computer (never an online one).
  function speak(markdown) {
    if (!store.get("agentd.voice.speak", false)) return;
    const text = markdown.replace(/```[\s\S]*?```/g, " ").replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/https?:\/\/\S+/g, "a link").replace(/[*_#`>|]/g, "").replace(/\s+/g, " ").trim();
    const short = text.length > 420 ? text.slice(0, 420).replace(/[^.!?।]*$/, "") || text.slice(0, 420) : text;
    if (!short) return;
    window.speechSynthesis.cancel();
    const speech = new SpeechSynthesisUtterance(short);
    const language = store.get("agentd.voice.language", "") || navigator.language.slice(0, 2);
    const local = window.speechSynthesis.getVoices().filter((v) => v.localService);
    if (!local.length) return;
    speech.voice = local.find((v) => v.lang.toLowerCase().startsWith(language)) || local.find((v) => v.default) || local[0];
    speech.rate = 1.1;
    spoken = { text: short, ended: 0 };
    speech.onend = speech.onerror = () => { if (spoken.text === short) spoken.ended = Date.now(); };
    window.speechSynthesis.speak(speech);
  }
  const hush = () => window.speechSynthesis.cancel();

  const clean = (text) => text.toLowerCase().replace(/[.!,।]/g, "").trim();
  const isStop = (text) => /^(stop|stop it|stop that|cancel|cancel that|wait stop|ruko|ruk jao|bas)$/.test(clean(text));
  const isAllow = (text) => /^(allow|allow it|yes allow|allow once)$/.test(clean(text));
  const isDeny = (text) => /^(deny|don't allow|do not allow|don't do it|deny it)$/.test(clean(text));

  // Downloads the speech model, reporting progress. Resolves when ready.
  async function prepare(model, onProgress) {
    let status = await api("/api/voice/prepare", { method: "POST", body: JSON.stringify({ model }) });
    for (;;) {
      if (status.error) throw new Error(status.error);
      const wanted = status.models.find((m) => m.id === model);
      if (wanted.ready && !status.downloading) return status;
      onProgress(status.progress);
      await new Promise((r) => setTimeout(r, 400));
      status = await api("/api/voice");
    }
  }

  return { listen, stop, speak, hush, prepare, isStop, isAllow, isDeny, sentenceFinder, withoutEcho, get on() { return Boolean(mic); } };
})();
