"use strict";
// Hands microphone sound to voice.js in blocks of about 32 ms.
class Mic extends AudioWorkletProcessor {
  constructor() { super(); this.block = new Float32Array(512); this.used = 0; }
  process(inputs) {
    const channel = inputs[0][0];
    if (channel) for (const sample of channel) {
      this.block[this.used++] = sample;
      if (this.used === this.block.length) { this.port.postMessage(this.block.slice()); this.used = 0; }
    }
    return true;
  }
}
registerProcessor("agentd-mic", Mic);
