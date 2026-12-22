// Reads {signals, options} on stdin, prints the ranked rows. Called by pipeline/ics/consensus.py.
import { rankStocks } from "../lib/consensusRanking.js";
let s = ""; for await (const c of process.stdin) s += c;
const { signals, options } = JSON.parse(s);
process.stdout.write(JSON.stringify(rankStocks(signals, options).map(({ contributors, ...r }) => r)));
