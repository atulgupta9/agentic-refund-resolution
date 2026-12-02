# C5-01 policy search: pgvector vs BM25

Embeddings `text-embedding-3-small` (1536 dims). Same version filter for both; top-1 clause.

**pgvector 10/15, BM25 3/15.** Hand-written questions, so this is a small spot check, not a benchmark.

| Category | Question | Correct | pgvector | BM25 |
|---|---|---|---|---|
| Electronics | my phone screen came cracked in the box | RP-v3-DEF-01 | ❌ CG-ELEC-01 | ❌ CG-ELEC-01 |
| Electronics | the laptop dies after a few months, can you fix it | WT-01 | ✅ WT-01 | ✅ WT-01 |
| Electronics | I dropped it in water, will you repair it free | WT-02 | ✅ WT-02 | ❌ CG-ELEC-01 |
| Electronics | how long after it arrives can I send it back | RP-v3-GEN-01, RP-v3-WIN-ELEC-FP | ❌ RP-v3-DEF-01 | ❌ RP-v3-SER-01 |
| Electronics | can I get my money back on my card instead of a voucher | RP-v3-REF-01 | ✅ RP-v3-REF-01 | ❌ RP-v3-GEN-01 |
| Fashion | I wore the shirt once, can I still give it back | RP-v3-CON-01 | ✅ RP-v3-CON-01 | ❌ CG-FASH-01 |
| Fashion | I live in a small town, do I get extra days | RP-v3-REG-01 | ✅ RP-v3-REG-01 | ❌ RP-v3-SER-01 |
| Fashion | the parcel came empty | RP-v3-DEF-01 | ✅ RP-v3-DEF-01 | ✅ RP-v3-DEF-01 |
| Fashion | they sent me a different shirt from what I bought | RP-v3-DEF-01 | ❌ CG-FASH-01 | ❌ RP-v3-REF-01 |
| Fashion | kapda pehen liya ek baar, wapas ho jayega? | RP-v3-CON-01 | ❌ RP-v3-REF-01 | ❌ CG-FASH-01 |
| Beauty | I opened the cream and tried it, can I return it | RP-v3-BEA-01, RP-v3-CON-01 | ❌ RP-v3-WIN-BEAU-FP | ✅ RP-v3-BEA-01 |
| Beauty | the lotion gave me a rash | CG-BEAU-01, RP-v3-DEF-01 | ✅ CG-BEAU-01 | ❌ WT-01 |
| Beauty | does make-up have any guarantee | WT-03 | ✅ WT-03 | ❌ WT-02 |
| Home | I have sent back lots of things this quarter, is that a problem | RP-v3-SER-01 | ✅ RP-v3-SER-01 | ❌ RP-v3-DEF-01 |
| Home | which rules apply, the ones from when I ordered or today | RP-v3-GEN-01 | ✅ RP-v3-GEN-01 | ❌ RP-v3-DEF-01 |
