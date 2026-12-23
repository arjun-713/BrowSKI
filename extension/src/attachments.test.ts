import { describe, expect, it } from "vitest";
import {
  attachmentChunks,
  checkAttachment,
  isAttachmentChunk,
  isAttachmentIdList,
  MAX_ATTACHMENT_BYTES,
  type AttachmentChunk,
} from "./attachments";

const ID = "3f2b8c1e-0000-4000-8000-000000000001";

/** jsdom's Blob has no arrayBuffer, so give the reader what it needs. */
function fakeFile(name: string, bytes: Uint8Array): File {
  return {
    name,
    size: bytes.length,
    slice: (start: number, end: number) => ({
      arrayBuffer: async () => bytes.slice(start, end).buffer,
    }),
  } as unknown as File;
}

describe("attachment transfer", () => {
  it("splits a file into valid pieces that join to the same bytes", async () => {
    const bytes = Uint8Array.from({ length: 800 * 1024 }, (_, index) => index % 256);
    const chunks: AttachmentChunk[] = [];
    for await (const chunk of attachmentChunks(ID, fakeFile("scan.pdf", bytes))) {
      chunks.push(chunk);
    }
    expect(chunks.map((chunk) => chunk.index)).toEqual([0, 1]);
    expect(chunks.every(isAttachmentChunk)).toBe(true);
    const joined = chunks.map((chunk) => atob(chunk.data)).join("");
    expect(joined.length).toBe(bytes.length);
    expect(joined.charCodeAt(799_999)).toBe(bytes[799_999]);
  });

  it("refuses empty and oversized files before sending anything", () => {
    expect(() => checkAttachment({ name: "a.pdf", size: 0 } as File)).toThrow("empty");
    expect(() =>
      checkAttachment({ name: "a.pdf", size: MAX_ATTACHMENT_BYTES + 1 } as File),
    ).toThrow("under 10 MB");
  });

  it("validates chunk and ID messages", () => {
    const chunk = { attachmentId: ID, name: "a.pdf", size: 3, index: 0, data: "YWJj" };
    expect(isAttachmentChunk(chunk)).toBe(true);
    expect(isAttachmentChunk({ ...chunk, attachmentId: "../x" })).toBe(false);
    expect(isAttachmentChunk({ ...chunk, size: MAX_ATTACHMENT_BYTES + 1 })).toBe(false);
    expect(isAttachmentIdList([ID])).toBe(true);
    expect(isAttachmentIdList([])).toBe(false);
    expect(isAttachmentIdList([ID, ID])).toBe(false);
  });
});
