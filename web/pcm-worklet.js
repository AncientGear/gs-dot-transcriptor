// Runs on the audio thread: mixes to mono, downsamples to 16 kHz, converts to
// PCM16 and posts ~100 ms chunks plus a level reading to the main thread.
const TARGET_RATE = 16000;
const CHUNK = TARGET_RATE / 10;

class PcmWorklet extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / TARGET_RATE;
    this.pos = 0; // fractional read position into the incoming stream
    this.carry = new Float32Array(0);
    this.out = new Int16Array(CHUNK);
    this.outLen = 0;
    this.peak = 0;
  }

  process(inputs) {
    const input = inputs[0];
    if (!input || input.length === 0 || input[0].length === 0) return true;

    const n = input[0].length;
    const mono = new Float32Array(this.carry.length + n);
    mono.set(this.carry);
    for (let c = 0; c < input.length; c++) {
      const ch = input[c];
      for (let i = 0; i < n; i++) mono[this.carry.length + i] += ch[i] / input.length;
    }

    // Box-filter downsampling: average the source samples each output sample covers.
    while (this.pos + this.ratio <= mono.length) {
      const start = Math.floor(this.pos);
      const end = Math.floor(this.pos + this.ratio);
      let sum = 0;
      for (let i = start; i < end; i++) sum += mono[i];
      const v = Math.max(-1, Math.min(1, sum / Math.max(1, end - start)));
      this.peak = Math.max(this.peak, Math.abs(v));
      this.out[this.outLen++] = v < 0 ? v * 0x8000 : v * 0x7fff;
      if (this.outLen === CHUNK) this.flush();
      this.pos += this.ratio;
    }
    const keep = Math.floor(this.pos);
    this.carry = mono.slice(keep);
    this.pos -= keep;
    return true;
  }

  flush() {
    const chunk = this.out.slice(0, this.outLen);
    this.port.postMessage({ pcm: chunk.buffer, level: this.peak }, [chunk.buffer]);
    this.outLen = 0;
    this.peak = 0;
  }
}

registerProcessor('pcm-worklet', PcmWorklet);
