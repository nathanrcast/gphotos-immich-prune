# GX-19: Zip reader and streaming SHA-1

**Status:** TODO · **Wave:** 5 · **Depends on:** GX-05 · **Size:** M · **Risk:** –

## Goal
Read multi-gigabyte Google zips from a file the user picks, without loading them into memory.

## Files
`extension/lib/{zip,sha1,sha1-worker}.js`, `tests/js/{zip,sha1}.test.js`

## Interface
```js
openZip(blob) → { entries: [{ name, size, compressedSize, method, crc32, modified }] }
entryBlob(zip, entry) → Blob            // stored: a slice, no copy; deflate: DecompressionStream('deflate-raw')
sha1(blob, onProgress) → { hex, crc32 }
```

## Tasks
1. Read the central directory from the end with `blob.slice`. Support stored, deflate, Zip64 and UTF-8 names.
2. Incremental SHA-1 in plain JS in a worker, because `crypto.subtle` needs the whole file at once. Compute CRC-32 in the same pass.
3. Refuse with a clear message: encrypted entries, other methods, overlapping entries, sizes that don't add up, truncated files, more than 100,000 entries. An entry that inflates past its stated size is stopped at that size.
4. Entry names are labels only: strip folders, never treat them as paths.

## Acceptance
- [ ] SHA-1 matches Node's `crypto` for sizes 0, 55, 56, 63, 64, 65 bytes and 100 MB.
- [ ] A generated 4 GB+ Zip64 file (`fs.openAsBlob`) is read and hashed with memory use under 300 MB.
- [ ] Damaged and hostile zips fail cleanly, one test each.

## Do not
Add a zip or hash library.

## Verify
`node --test tests/js/zip.test.js tests/js/sha1.test.js`
