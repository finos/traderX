// Keep the line protocol outside the rule so only MoonBit computes the fill.
import { createInterface } from 'node:readline';
import { pathToFileURL } from 'node:url';

const { fill } = await import(pathToFileURL(process.argv[2]));
for await (const line of createInterface({ input: process.stdin })) {
  const [remaining, threshold] = line.split(' ').map(Number);
  console.log(fill(remaining, threshold));
}
