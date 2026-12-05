// Local PCM capture only. No Web Speech API or remote assets.
const start = document.querySelector('#record-start');
const stop = document.querySelector('#record-stop');
const status = document.querySelector('#record-status');
let context, stream, source, recorder, chunks, timer;
start.onclick = async () => {
  try {
    stream = await navigator.mediaDevices.getUserMedia({audio: true});
    context = new AudioContext();
    await context.resume();
    chunks = [];
    source = context.createMediaStreamSource(stream);
    recorder = context.createScriptProcessor(4096, 1, 1);
    recorder.onaudioprocess = event => chunks.push(new Float32Array(event.inputBuffer.getChannelData(0)));
    source.connect(recorder);
    recorder.connect(context.destination);
    start.disabled = true;
    stop.disabled = false;
    status.textContent = 'Recording locally. Speak the labelled answers; stop within 60 seconds.';
    timer = setTimeout(() => stop.click(), 60000);
  } catch (error) {
    if (stream) stream.getTracks().forEach(track => track.stop());
    if (context) await context.close();
    status.textContent = 'Microphone unavailable. Upload a mono 16 kHz PCM16 WAV or use manual intake.';
  }
};
stop.onclick = async () => {
  clearTimeout(timer);
  stop.disabled = true;
  recorder.disconnect();
  source.disconnect();
  stream.getTracks().forEach(track => track.stop());
  const rate = context.sampleRate;
  await context.close();
  const total = chunks.reduce((n, c) => n + c.length, 0);
  const samples = new Float32Array(total);
  let offset = 0;
  for (const chunk of chunks) { samples.set(chunk, offset); offset += chunk.length; }
  const count = Math.floor(total * 16000 / rate);
  const wav = new ArrayBuffer(44 + count * 2);
  const view = new DataView(wav);
  const write = (at, text) => [...text].forEach((c, i) => view.setUint8(at + i, c.charCodeAt(0)));
  write(0, 'RIFF'); view.setUint32(4, 36 + count * 2, true); write(8, 'WAVE');
  write(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true);
  view.setUint16(22, 1, true); view.setUint32(24, 16000, true); view.setUint32(28, 32000, true);
  view.setUint16(32, 2, true); view.setUint16(34, 16, true); write(36, 'data');
  view.setUint32(40, count * 2, true);
  for (let i = 0; i < count; i++) {
    const sample = Math.max(-1, Math.min(1, samples[Math.floor(i * rate / 16000)]));
    view.setInt16(44 + i * 2, sample * (sample < 0 ? 32768 : 32767), true);
  }
  await sendAudio(new Blob([wav], {type: 'audio/wav'}));
  start.disabled = false;
};
async function sendAudio(blob) {
  if (blob.size > 3900000) { status.textContent = 'Recording too large; maximum 110 seconds.'; return; }
  status.textContent = 'Transcribing locally…';
  const reader = new FileReader();
  reader.onload = () => {
    document.querySelector('#audio-data').value = reader.result.split(',')[1];
    document.querySelector('#audio-form').requestSubmit();
  };
  reader.readAsDataURL(blob);
}
document.querySelector('#upload').onchange = event => {
  const file = event.target.files[0];
  if (file) sendAudio(file);
};
