import { z } from "zod";

export const APPLICATION_FILES_PATH = "/api/application-files";
export const APPLICATION_FILE_RESOURCES_PATH = "/api/application-file-resources";
export const APPLICATION_FILE_MAX_BYTES = 50 * 1024 * 1024;
export const APPLICATION_FILE_JSON_MAX_BYTES = 2 * 1024 * 1024;
export const APPLICATION_FILE_RESOURCE_TTL_SECONDS = 15 * 60;

/** Canonical logical paths never contain filesystem or URL traversal syntax. */
export const applicationFilePathSchema = z.string().min(1).max(1024).refine(value =>
  value === value.normalize("NFC") && !/[\\\\%?#:]/u.test(value)
  && !Array.from(value).some(character => character.charCodeAt(0) <= 31 || character.charCodeAt(0) === 127)
  && value.split("/").every(part => part.length > 0 && part !== "." && part !== ".."),
"Expected a canonical relative file path");
export const applicationFilePrefixSchema = z.union([
  z.literal(""),
  z.string().endsWith("/").transform(value => value.slice(0, -1)).pipe(applicationFilePathSchema).transform(value => `${value}/`),
]);
export const applicationFileRevisionSchema = z.string().uuid();
export const applicationFileWriteOptionsSchema = z.union([
  z.object({ ifNoneMatch: z.literal("*") }).strict(),
  z.object({ ifMatch: applicationFileRevisionSchema }).strict(),
]);
export type ApplicationFileWriteOptions = z.infer<typeof applicationFileWriteOptionsSchema>;
export const applicationFileMetadataSchema = z.object({
  path: applicationFilePathSchema,
  type: z.literal("file"),
  revision: applicationFileRevisionSchema,
  size: z.number().int().nonnegative(),
  mime: z.string(),
  modifiedAt: z.string().datetime(),
}).strict();
export type ApplicationFileMetadata = z.infer<typeof applicationFileMetadataSchema>;
export const applicationFileEntrySchema = z.union([
  applicationFileMetadataSchema,
  z.object({ path: applicationFilePrefixSchema, type: z.literal("directory"), modifiedAt: z.string().datetime() }).strict(),
]);
export const applicationFileListSchema = z.object({
  entries: z.array(applicationFileEntrySchema), nextCursor: z.string().nullable(),
}).strict();
export type ApplicationFileList = z.infer<typeof applicationFileListSchema>;
export const applicationFileSourceSchema = z.discriminatedUnion("kind", [
  z.object({ kind: z.literal("attachment"), sessionId: z.string().uuid(), path: applicationFilePathSchema }).strict(),
  z.object({ kind: z.literal("artifact"), sessionId: z.string().uuid(), artifactId: z.string().uuid() }).strict(),
]);
export type ApplicationFileSource = z.infer<typeof applicationFileSourceSchema>;
export const applicationResourceAccessSchema = z.object({
  id: z.string().uuid(), baseUrl: z.string(), expiresAt: z.string().datetime(),
}).strict();
export type ApplicationResourceAccess = z.infer<typeof applicationResourceAccessSchema>;

export interface ApplicationFilesClient {
  writeFile(path: string, data: File | Blob | ArrayBuffer | Uint8Array | string, options: ApplicationFileWriteOptions & { mime?: string }): Promise<ApplicationFileMetadata>;
  readFile(path: string): Promise<{ data: Blob; metadata: ApplicationFileMetadata }>;
  statFile(path: string): Promise<ApplicationFileMetadata>;
  listFiles(options?: { prefix?: string; cursor?: string; limit?: number }): Promise<ApplicationFileList>;
  readSource(source: ApplicationFileSource): Promise<Blob>;
  openResourceAccess(root: string): Promise<ApplicationResourceAccess>;
  getResourceUrl(path: string): Promise<string>;
  revokeResourceAccess(id: string): Promise<void>;
  copy(source: string, destination: string): Promise<void>;
  move(source: string, destination: string): Promise<void>;
  remove(path: string, options?: { recursive?: boolean; ifMatch?: string }): Promise<void>;
}
