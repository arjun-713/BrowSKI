import { isPlainRecord } from "./protocol";

/** Files for the General agent. Limits mirror `engines/attachments.py`. */
export const MAX_ATTACHMENTS = 5;
export const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;
// A multiple of three, so every piece is valid Base64 on its own.
const CHUNK_BYTES = 768 * 1024;
const MAX_CHUNK_CHARS = (CHUNK_BYTES / 3) * 4;

export type AttachmentChunk = {
  attachmentId: string;
  name: string;
  size: number;
  index: number;
  data: string;
};

export function checkAttachment(file: File): void {
  if (file.size === 0) throw new Error(`${file.name} is empty.`);
  if (file.size > MAX_ATTACHMENT_BYTES) {
    throw new Error(`${file.name} is too large. Choose a file under 10 MB.`);
  }
}

export async function* attachmentChunks(
  attachmentId: string,
  file: File,
): AsyncGenerator<AttachmentChunk> {
  for (let index = 0; index * CHUNK_BYTES < file.size; index += 1) {
    const start = index * CHUNK_BYTES;
    const bytes = new Uint8Array(
      await file.slice(start, start + CHUNK_BYTES).arrayBuffer(),
    );
    yield {
      attachmentId,
      name: file.name.slice(0, 160) || "file",
      size: file.size,
      index,
      data: toBase64(bytes),
    };
  }
}

export function isAttachmentChunk(value: unknown): value is AttachmentChunk {
  return (
    isPlainRecord(value) &&
    isAttachmentId(value.attachmentId) &&
    typeof value.name === "string" &&
    value.name.length > 0 &&
    value.name.length <= 160 &&
    Number.isInteger(value.size) &&
    (value.size as number) > 0 &&
    (value.size as number) <= MAX_ATTACHMENT_BYTES &&
    Number.isInteger(value.index) &&
    (value.index as number) >= 0 &&
    typeof value.data === "string" &&
    value.data.length > 0 &&
    value.data.length <= MAX_CHUNK_CHARS
  );
}

export function isAttachmentIdList(value: unknown): value is string[] {
  return (
    Array.isArray(value) &&
    value.length > 0 &&
    value.length <= MAX_ATTACHMENTS &&
    value.every(isAttachmentId) &&
    new Set(value).size === value.length
  );
}

function isAttachmentId(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f-]{36}$/.test(value);
}

function toBase64(bytes: Uint8Array): string {
  // Spreading a whole piece into one call would exceed the argument limit.
  const step = 0x8000;
  let binary = "";
  for (let start = 0; start < bytes.length; start += step) {
    binary += String.fromCharCode(...bytes.subarray(start, start + step));
  }
  return btoa(binary);
}
