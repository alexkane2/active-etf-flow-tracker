// Reads {signals, options} on stdin, prints the ranked rows: one period when options.window is given, else the blended score. Called by pipeline/ics/consensus.py.
import { rankStocks, rankBlend } from "../lib/consensusRanking.js";
let s = ""; for await (const c of process.stdin) s += c;
const { signals, options } = JSON.parse(s);
process.stdout.write(JSON.stringify((options.window ? rankStocks : rankBlend)(signals, options).map(({ contributors, ...r }) => r)));
