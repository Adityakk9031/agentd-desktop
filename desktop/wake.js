"use strict";
// "Hey agentd": hears its wake words while the bar is closed.
//
// Windows' own speech recogniser does the listening, on this computer. It only
// reports sentences that begin with the wake words; everything else is dropped
// inside that process and never reaches agentd. Off until the user turns it on.
// Jiwa (MIT) has the same idea; this code is our own.

const { spawn } = require("node:child_process");

// How speech recognition may hear "agentd", said "agent dee"
const NAMES = ["agent dee", "agent d", "agent"];
const GREETINGS = ["hey", "hi", "hello", "okay", "ok"];
const SURE = 0.75;   // open at once
const MAYBE = 0.3;   // check the sound with the better speech model first

// One line of JSON per wake: how sure it is, and the sentence as a WAV file in base64
const SCRIPT = `
$ErrorActionPreference = 'Stop'
$parent = [int]$env:AGENTD_WAKE_PARENT
function Say($o) { [Console]::Out.WriteLine(($o | ConvertTo-Json -Compress)); [Console]::Out.Flush() }
try {
  Add-Type -AssemblyName System.Speech
  $info = [System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | Where-Object { $_.Culture.TwoLetterISOLanguageName -eq 'en' } | Select-Object -First 1
  if (-not $info) { Say @{ error = 'language' }; exit 3 }
  $engine = New-Object System.Speech.Recognition.SpeechRecognitionEngine $info
  $wake = New-Object System.Speech.Recognition.Choices
  foreach ($g in '${GREETINGS.join(",")}'.Split(',')) { foreach ($n in '${NAMES.join(",")}'.Split(',')) { $wake.Add("$g $n") } }
  $b = New-Object System.Speech.Recognition.GrammarBuilder
  $b.Culture = $info.Culture
  $b.Append($wake)
  $alone = New-Object System.Speech.Recognition.Grammar $b
  $alone.Name = 'wake'
  $c = New-Object System.Speech.Recognition.GrammarBuilder
  $c.Culture = $info.Culture
  $c.Append($wake)
  $c.AppendDictation()
  $more = New-Object System.Speech.Recognition.Grammar $c
  $more.Name = 'wake'
  $other = New-Object System.Speech.Recognition.DictationGrammar
  $other.Name = 'other'
  foreach ($g in $alone, $more, $other) { $engine.LoadGrammar($g) }
  $engine.UpdateRecognizerSetting('CFGConfidenceRejectionThreshold', 20)  # accents score low; unsure ones are checked again
  $engine.EndSilenceTimeout = [TimeSpan]::FromMilliseconds(500)
  $engine.EndSilenceTimeoutAmbiguous = [TimeSpan]::FromMilliseconds(700)
  if ($env:AGENTD_WAKE_WAV) { $engine.SetInputToWaveFile($env:AGENTD_WAKE_WAV) }
  else { try { $engine.SetInputToDefaultAudioDevice() } catch { Say @{ error = 'microphone' }; exit 4 } }
  Say @{ ready = $true }
  while ($true) {
    if ($parent -and -not (Get-Process -Id $parent -ErrorAction SilentlyContinue)) { exit 0 }
    try { $r = $engine.Recognize([TimeSpan]::FromSeconds(5)) }
    catch [InvalidOperationException] { exit 0 }
    if ($null -eq $r) { if ($env:AGENTD_WAKE_WAV -and $engine.AudioPosition -eq $last) { exit 0 }; $last = $engine.AudioPosition; continue }
    if ($r.Grammar.Name -ne 'wake' -or $null -eq $r.Audio) { continue }
    $n = [Math]::Min(3, $r.Words.Count)
    $sure = ($r.Words | Select-Object -First $n | Measure-Object Confidence -Average).Average
    if ($sure -lt ${MAYBE}) { continue }
    $stream = New-Object System.IO.MemoryStream
    $r.Audio.WriteToWaveStream($stream)
    Say @{ sure = [Math]::Round($sure, 3); more = ($r.Words.Count -gt 3); wav = [Convert]::ToBase64String($stream.ToArray()) }
  }
} catch { Say @{ error = 'failed'; detail = $_.Exception.Message }; exit 5 }
`;

// Starts listening; returns stop(). onWake gets { sure, more, wav }, onError a word for what went wrong.
function listenForWake({ onWake, onError, onReady = () => {}, wav = "", parent = process.pid }) {
  const child = spawn("powershell.exe", ["-NoProfile", "-NonInteractive", "-EncodedCommand", Buffer.from(SCRIPT, "utf16le").toString("base64")], {
    windowsHide: true, stdio: ["ignore", "pipe", "ignore"],
    env: { ...process.env, AGENTD_WAKE_PARENT: String(parent), AGENTD_WAKE_WAV: wav },
  });
  let stopped = false, failed = false, rest = "";
  const fail = (why) => { if (!stopped && !failed) { failed = true; onError(why); } };
  child.stdout.setEncoding("utf-8");
  child.stdout.on("data", (chunk) => {
    const lines = (rest + chunk).split("\n");
    rest = lines.pop();
    for (const line of lines) {
      let said;
      try { said = JSON.parse(line); } catch { continue; }
      if (stopped) return;
      if (said.error) fail(said.error);
      else if (said.ready) onReady();
      else onWake(said);
    }
  });
  child.on("error", () => fail("failed"));
  child.on("exit", (code) => { if (code || !wav) fail("failed"); });
  return () => { stopped = true; child.kill(); };
}

module.exports = { listenForWake, SURE, MAYBE };
