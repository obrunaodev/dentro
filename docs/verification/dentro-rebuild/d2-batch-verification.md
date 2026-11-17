# D2 native batch reuse

The ordinary `rebuild.extraction.cli work` command stages one body when its first
uncached page needs Poppler. Each later uncached page in the same batch uses the
same private staged PDF, document hash, page count, and tool version. Every page
still gets its own claim, authority check, token, and checkpoint. Cached pages
can complete without reaching storage or Poppler. The staging folder is cleaned
up when the batch exits.

One command claims up to 100 pages during a 90-second claim window. A page already
claimed keeps its normal Poppler deadline, starting after any initial storage
read. A failed initial read or inspection records the page failure and stops that
batch from repeating the same staging work. Later batches can resume.

The real S3/Poppler/PostgreSQL regression counted one body read and one `pdfinfo`
invocation for two pages. Both page invocations used the same staged path. Replay
caused zero extra I/O. An interrupted worker left a committed first page, and its
successor processed only the second. QA also verified slow storage and late-claim
timing at the I/O boundary.

```text
Ran 24 tests in 17.426s

OK
```

Keeping the original single-page path inside the batch would preserve the claims
but repeatedly transfer and inspect the entire body. The new batch keeps claims
independent while reusing the already verified local PDF.
