"use strict";
// Talking to agentd: microphone, finding where a sentence ends, speech to text
// (done by the local runtime, so the sound stays on this computer) and spoken replies.

const Voice = (() => {
  const RATE = 16000;
  const BLOCK_MS = 32;
  const END_MS = 850;          // this much silence ends a sentence
  const EARLY_MS = 320;        // after this much, speech to text already starts (Opensky, MIT, does this too)
  const INSTANT_MS = 480;      // a complete simple command ("scroll down") does not wait for the rest
  const EARLY_MAX_MS = 4000;   // only for short sentences, and once for each: a wasted try costs time
  const MIN_SPEECH_MS = 200;   // shorter sounds are clicks and coughs
  const MAX_MS = 45000;
  const STEADY_BLOCKS = 94;    // about 3 s: speech dips within that time, even in an echoing room; a fan does not

  const OVER_MS = 2600;        // while agentd talks there may be no silence, so what is heard is cut into pieces
  const ECHO_TAIL_MS = 700;    // its last words are still in the room for this long

  let mic = null;              // { stream, context, node }
  let commands = false;        // the voice bar: a misheard name ("Spotty Pie") is put right
  let turn = 0;                // goes up with every stop, so a microphone that was still starting is let go
  let spoken = { text: "", ended: 0 };  // what agentd is saying, or said last
  const talking = () => window.speechSynthesis.speaking || Date.now() - spoken.ended < ECHO_TAIL_MS;

  async function transcribe(samples) {
    const pcm = new Int16Array(samples.length);
    for (let i = 0; i < samples.length; i++) pcm[i] = Math.max(-1, Math.min(1, samples[i])) * 32767;
    const headers = { "Content-Type": "application/octet-stream" };
    if (TOKEN) headers.Authorization = `Bearer ${TOKEN}`;
    const language = encodeURIComponent(store.get("agentd.voice.language", ""));
    const response = await fetch(`/api/voice/transcribe?language=${language}${commands ? "&commands=1" : ""}`, { method: "POST", headers, body: pcm.buffer });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "Could not turn that into text.");
    return data;                // { text, instant }: instant = a complete command that needs no AI
  }

  // The samples of a WAV file (16-bit) in base64, at the rate the speech model wants
  function fromWav(base64) {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0)), view = new DataView(bytes.buffer);
    let at = 12, rate = RATE, channels = 1, sound = new Float32Array(0);
    while (at + 8 <= bytes.length) {
      const name = String.fromCharCode(...bytes.slice(at, at + 4)), size = Math.min(view.getUint32(at + 4, true), bytes.length - at - 8);
      if (name === "fmt ") { channels = view.getUint16(at + 10, true); rate = view.getUint32(at + 12, true); }
      if (name === "data") {
        const count = Math.floor(size / 2 / channels), length = Math.floor(count * RATE / rate);
        sound = new Float32Array(length);
        for (let i = 0; i < length; i++) sound[i] = view.getInt16(at + 8 + Math.floor(i * rate / RATE) * 2 * channels, true) / 32768;
      }
      at += 8 + size + (size % 2);
    }
    return sound;
  }

  // "Hey agentd, open YouTube" -> { woken: true, rest: "open YouTube" }
  const WAKE = /^\W*(?:hey|hi|hello|ok|okay|a|hay)?\W*agent[\s-]*(?:d|dee|di|de|t|tea|the)?\b[\s,.!?:-]*/i;
  const GREETED = /^\W*(?:hey|hi|hello|ok|okay|hay)\W/i;
  function afterWake(text) {
    const wake = text.match(WAKE);
    if (!wake) return { woken: false, rest: text.trim() };
    const named = /agent[\s-]*(?:d|dee|di|de)\b|agent\s*,/i.test(wake[0]);  // "Hey agent, open..." is the same, heard less well
    const rest = text.slice(wake[0].length).trim();
    // "Hey agent" alone counts; "the agent said..." and "hey agent is waiting" do not
    const woken = GREETED.test(text) && (named || !rest);
    return { woken, rest: woken || (named && rest) ? rest : text.trim() };
  }

  // The sound of a command after the wake words may still begin with the end of the name: "D, open YouTube"
  const afterName = (text) => afterWake(text).rest.replace(/^\W*(?:d|dee|di|de)\b[\s,.!?:-]*/i, "").trim();

  // Splits a stream of blocks into sentences by loudness, following the room's own noise level.
  // While agentd itself talks, a long stretch of sound is handed over in pieces (cut = true).
  // onEarly may start on the text during the pause; it returns { text: Promise, instant }.
  // feed.finish() ends the sentence now; it returns whether anything was said.
  function sentenceFinder(onSentence, onLevel, over = () => false, onEarly = null, endMs = END_MS) {
    let overlap = false, early = null, tried = false;
    const join = (said) => {
      const samples = new Float32Array(said.length * said[0].length);
      said.forEach((b, i) => samples.set(b, i * b.length));
      return samples;
    };
    let noise = 0.004, speaking = false, quiet = 0, loud = 0, blocks = [];
    const before = [];         // a little sound from before the first word, so its start is not cut off
    const levels = [];
    const end = (cut) => {
      const said = blocks, enough = loud >= MIN_SPEECH_MS, during = overlap, ready = early;
      speaking = false; overlap = false; loud = 0; quiet = 0; blocks = []; early = null; tried = false;
      if (enough) onSentence(join(said), ready ? { during, cut, early: ready } : { during, cut });
      return enough;
    };
    const feed = (block) => {
      let sum = 0;
      for (const v of block) sum += v * v;
      const level = Math.sqrt(sum / block.length);
      levels.push(level);
      if (levels.length > STEADY_BLOCKS) levels.shift();
      if (levels.length === STEADY_BLOCKS) noise = Math.max(noise, Math.min(...levels) * 1.5);  // steady sound is the room, not someone talking
      const threshold = speaking ? Math.max(0.004, noise * 1.7) : Math.max(0.006, noise * 2.5);  // once someone talks, softer words count too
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
      if (level > threshold) { loud += BLOCK_MS; quiet = 0; early = null; } else quiet += BLOCK_MS;  // went on talking: that text was not all
      if (onEarly && !tried && !overlap && quiet >= EARLY_MS && loud >= MIN_SPEECH_MS && blocks.length * BLOCK_MS <= EARLY_MAX_MS) {
        tried = true;
        early = onEarly(join(blocks));
      }
      const cut = quiet < endMs && !(early && early.instant && quiet >= INSTANT_MS);
      if (cut && blocks.length * BLOCK_MS < (overlap ? OVER_MS : MAX_MS)) return;
      end(cut);
    };
    feed.finish = () => speaking && end(false);
    return feed;
  }

  const STOP_WORDS = ["stop", "cancel", "wait", "ruko", "bas", "रुको", "बस"];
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

  // Listens until stop() is called. onText gets each sentence as text; onEmpty is told when there were no words in one.
  // Talking over a spoken answer silences it, and what was said counts.
  async function listen({ onText, onLevel, onThinking, onError, onEmpty, endMs }) {
    stop();
    const started = turn;
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
    if (started !== turn) { stream.getTracks().forEach((track) => track.stop()); return; }  // stopped while starting
    const context = new AudioContext({ sampleRate: RATE });
    const mine = { stream, context, node: null, feed: null, waiting: 0 };
    mic = mine;
    await context.audioWorklet.addModule("mic-worklet.js");
    if (mic !== mine) { release(mine); return; }  // stopped while starting
    api("/api/voice/warm", { method: "POST" }).catch(() => {});  // ready by the time the first sentence ends
    mine.node = new AudioWorkletNode(context, "agentd-mic");
    let begun = "", timer = 0;  // the first piece of something said over a spoken answer
    const deliver = (text) => { clearTimeout(timer); begun = ""; if (mic === mine && text) onText(text); };
    const startEarly = (samples) => {
      const early = { instant: false, text: transcribe(samples).then((d) => { early.instant = Boolean(d.instant); return d; }).catch(() => null) };
      return early;
    };
    const feed = sentenceFinder(async (samples, { during, cut, early }) => {
      const saying = spoken.text;
      clearTimeout(timer);
      mine.waiting += 1;
      if (onThinking) onThinking(true);
      try {
        const { text } = (early && await early.text) || await transcribe(samples);
        if (mic !== mine) return;
        const said = during ? withoutEcho(text, saying) : text;
        if (during && said) hush();
        const whole = `${begun} ${said}`.trim();
        if (during && cut && said && !isStop(whole)) {  // still talking: wait for the rest
          begun = whole;
          timer = setTimeout(() => deliver(begun), 3500);
        } else if (whole) deliver(whole);
        else if (onEmpty && !during) onEmpty();
      } catch (error) { if (mic === mine && onError) onError(error); }
      finally { mine.waiting -= 1; if (onThinking && mic === mine) onThinking(false); }
    }, onLevel, talking, startEarly, endMs);
    mine.feed = feed;
    mine.node.port.onmessage = (event) => { if (mic === mine && !mine.released) feed(event.data); };
    context.createMediaStreamSource(stream).connect(mine.node);
  }

  // The user is done talking: the microphone goes off, and what was said still arrives at onText.
  // Returns false when nothing was said.
  function finish() {
    if (!mic) return false;
    release(mic);
    return Boolean(mic.feed && mic.feed.finish()) || mic.waiting > 0;
  }

  function release(m) {
    if (m.released) return;
    m.released = true;
    m.stream.getTracks().forEach((track) => track.stop());  // the microphone light goes off
    if (m.context.state !== "closed") m.context.close();
  }

  function stop() {
    const old = mic;
    turn += 1;
    mic = null;
    if (old) release(old);
  }

  // Reads an answer aloud with a voice installed on this computer (never an online one).
  function speak(markdown, always = false) {
    if (!always && !store.get("agentd.voice.speak", false)) return;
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

  // A short rising sound: "I am listening"
  function chime() {
    try {
      const context = new AudioContext(), volume = context.createGain();
      volume.gain.value = 0.06;
      volume.connect(context.destination);
      [620, 880].forEach((pitch, i) => {
        const tone = context.createOscillator();
        tone.frequency.value = pitch;
        tone.connect(volume);
        tone.start(context.currentTime + i * 0.09);
        tone.stop(context.currentTime + i * 0.09 + 0.08);
      });
      setTimeout(() => context.close(), 500);
    } catch { /* only a hint */ }
  }

  const clean = (text) => text.toLowerCase().replace(/[.!?,।’']/g, "").replace(/\s+/g, " ").trim()
    .replace(/^(?:please|ok|okay|hey|no|oh|arre|arey) (?=(?:stop|cancel|wait|ruk|bas|band)\b)/, "").replace(/ (?:please|now|yaar|bhai|na|everything|agentd?)$/, "");
  const isStop = (text) => /^(stop|s?top|stop (it|that|this|now|the task|working|karo|stop)|cancel|cancel (it|that|this|the task)|wait|wait stop|hold on|enough|(thats )?enough|ruko|ruko ruko|ruk ja(o|iye)?|rukiye|bas|bas karo|bas bas|band karo|रुको|रुक जाओ|रुकिए|बस|बस करो|बंद करो|स्टॉप)$/.test(clean(text));
  // Going on needs a natural yes. What other people get to see, or what is gone for good, needs words that say so:
  // a yes from someone else in the room must not send a message.
  const isAllow = (text, sends = false) => (sends
    ? /^((yes |yeah |ok |okay |haan )?(allow|allow it|allow once|send|send it|post it|publish it|submit it|delete it|remove it|confirm|confirm it|approve|approve it)|bhej do|(haan )?bhej do|भेज दो|हाँ भेज दो|हां भेज दो)$/
    : /^(yes|yes yes|yeah|yep|yup|sure|ok|okay|alright|fine|correct|right|allow|allow it|allow once|approve|approve it|go ahead|go on|do it|continue|proceed|please do|(yes|yeah|ok|okay|sure) (please|allow|allow it|go ahead|do it|continue|you can|sure|karo|kar do)|yes|haa?n?|haa?n? (ji|karo|kar do|theek hai)|ji|ji haan|theek hai|thik hai|kar do|karo|हाँ|हां|हाँ जी|हां जी|जी|जी हाँ|हाँ करो|हां करो|हाँ कर दो|हां कर दो|कर दो|करो|ठीक है)$/).test(clean(text));
  const isAlways = (text) => /^(always|always allow|always allow it|allow always|allow all|allow everything|allow (it )?for this task|yes to all|yes always|(yes )?allow for the task|sab allow karo|hamesha)$/.test(clean(text));
  const isBye = (text) => /^(go to sleep|stop listening|that's all|thats all|that is all|bye|goodbye|bye bye|so jao|bas itna hi|thank you that's all)$/.test(clean(text));
  const isDeny = (text) => /^(no|no no|nope|nah|no thanks|no thank you|not now|never|deny|deny it|dont|do not|(no )?(dont|do not) (allow|allow it|do it|do that|do this|send|send it)|no (deny|cancel|leave it)|leave it|nahin?|nahin? (karo|mat karo|rehne do)|mat karo|mat bhejo|rehne do|नहीं|नहीं मत करो|नहीं करो|मत करो|रहने दो|ना)$/.test(clean(text));
  // Said into the room while nothing waits for an answer: not a task
  const isFiller = (text) => isAllow(text) || isDeny(text) || /^(h+m+|u+h+|u+m+|ah|oh|acha|accha|achha|thanks|thank you|shukriya|dhanyavaad|hello|hi|hey|अच्छा|धन्यवाद)$/.test(clean(text));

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

  return { listen, finish, stop, speak, hush, chime, prepare, transcribe, fromWav, afterWake, afterName, isStop, isAllow, isAlways, isDeny, isBye, isFiller, sentenceFinder, withoutEcho,
    expectCommands() { commands = true; }, get on() { return Boolean(mic); }, get talking() { return talking(); } };
})();
