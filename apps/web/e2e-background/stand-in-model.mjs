// Test double for a local Ollama server, used only by the background-mode browser specs.
// It lets the worker finish generation without a model key, so approval and delivery run
// for real. It says nothing about model quality.
import { readFileSync } from 'node:fs';
import { createServer } from 'node:http';

const content = readFileSync(new URL('./stand-in-reply.json', import.meta.url), 'utf8');
const reply = JSON.stringify({
  message: { role: 'assistant', content },
  done: true,
  done_reason: 'stop',
  prompt_eval_count: 1,
  eval_count: 1,
});

// The API's Ollama adapter only ever calls this loopback address.
createServer((request, response) => {
  request.resume();
  request.on('end', () => {
    response.writeHead(200, { 'Content-Type': 'application/json' });
    response.end(reply);
  });
}).listen(11434, '127.0.0.1');
