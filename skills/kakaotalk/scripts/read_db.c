// Answers one SQL statement from a copy of KakaoTalk's encrypted database, with the SQLite that is in macOS.
//   read_db FILE [ARCHIVE]     stdin: a line with the two keys (hex), then the statement; stdout: the rows as JSON
// SQLite gets the file through the few functions below. They decrypt a page in memory when SQLite asks for it, so nothing
// readable is ever on the disk. What KakaoTalk wrote last is only in FILE-wal: those pages are laid over the others.
// ARCHIVE is an ordinary database. The statement can use it as `kept`, together with the other. Neither is ever changed.
//
// The format is SQLCipher 3. A page has 1024 bytes: 976 of SQLite's, encrypted (AES-256-CBC), then the IV (16) and an
// HMAC-SHA1 (20) of both and the page number. The file begins with the salt of the keys (16) instead of SQLite's name.
#include <CommonCrypto/CommonCrypto.h>
#include <errno.h>
#include <fcntl.h>
#include <sqlite3.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/param.h>
#include <sys/stat.h>

#define PAGE 1024
#define USED 976
#define FRAME (24 + PAGE) // what FILE-wal is made of, after 32 bytes: a header and a page
#define STOP(...) (fprintf(stderr, __VA_ARGS__), exit(1))

typedef unsigned char byte;

static int files;            // how many there are to open: one or two
static byte keys[2][32];     // of the pages and of their HMACs
static unsigned pages;       // how many there are
static const byte **page_at; // where each one is, counted from 1

static unsigned number(const byte *p) { return (unsigned)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }

// ---- the pages ------------------------------------------------------------------------------------------------------

/// A whole file in memory. It is read ahead: SQLite wants the pages in no order, and one by one that takes twice as long.
static const byte *contents(const char *path, size_t *size) {
  struct stat about;
  int f = open(path, O_RDONLY);
  *size = f < 0 || fstat(f, &about) ? 0 : (size_t)about.st_size;
  if (!*size) return NULL;
  fcntl(f, F_RDADVISE, &(struct radvisory){0, (int)MIN(*size, INT_MAX)});
  const byte *all = mmap(NULL, *size, PROT_READ, MAP_PRIVATE, f, 0);
  if (all == MAP_FAILED) STOP("%s", strerror(errno));
  return all;
}

/// SQLite's checksum of a -wal file, which goes on from frame to frame.
static void add(unsigned sum[2], const byte *p, int size) {
  for (const unsigned *x = (const unsigned *)p, *end = x + size / 4; x < end; x += 2) {
    sum[0] += x[0] + sum[1];
    sum[1] += x[1] + sum[0];
  }
}

/// Finds every page. Of the -wal file counts what SQLite itself would take: all that is whole, up to the last commit.
static void find_pages(const byte *file, size_t file_size, const byte *wal, size_t wal_size) {
  pages = (unsigned)(file_size / PAGE);
  unsigned sum[2] = {0, 0};
  size_t end = 0;
  if (wal_size > 32) add(sum, wal, 24);
  for (size_t at = 32; at + FRAME <= wal_size; at += FRAME) {
    const byte *frame = wal + at;
    add(sum, frame, 8);
    add(sum, frame + 24, PAGE);
    // the sum began with the file, so it does not fit a frame that is left from before the file was begun anew either
    if (number(frame + 16) != sum[0] || number(frame + 20) != sum[1]) break;
    if (number(frame + 4)) { // a commit, with the number of pages from then on
      pages = number(frame + 4);
      end = at + FRAME;
    }
  }
  page_at = calloc((size_t)pages + 2, sizeof *page_at);
  for (unsigned n = 1; n <= pages && (size_t)n * PAGE <= file_size; n++) page_at[n] = file + (size_t)(n - 1) * PAGE;
  for (size_t at = 32; at < end; at += FRAME) {
    if (number(wal + at) <= pages) page_at[number(wal + at)] = wal + at + 24;
  }
}

/// Page n the way SQLite expects it.
static void decrypt(unsigned n, byte *out) {
  const byte *in = page_at[n];
  if (!in) STOP("page %u is missing", n);
  int salt = n == 1 ? 16 : 0;
  byte le[4] = {(byte)n, (byte)(n >> 8), (byte)(n >> 16), (byte)(n >> 24)}, sum[CC_SHA1_DIGEST_LENGTH];
  CCHmacContext mac;
  CCHmacInit(&mac, kCCHmacAlgSHA1, keys[1], sizeof keys[1]);
  CCHmacUpdate(&mac, in + salt, USED - salt + 16);
  CCHmacUpdate(&mac, le, sizeof le);
  CCHmacFinal(&mac, sum);
  if (timingsafe_bcmp(sum, in + USED + 16, sizeof sum)) {
    if (n == 1) STOP("the key does not open it");
    STOP("page %u is damaged", n);
  }
  size_t done;
  CCCrypt(kCCDecrypt, kCCAlgorithmAES, 0, keys[0], sizeof keys[0], in + USED, in + salt, USED - salt, out + salt,
          USED - salt, &done);
  memset(out + USED, 0, PAGE - USED);
  if (n == 1) memcpy(out, "SQLite format 3", 16);
}

// ---- the file SQLite sees --------------------------------------------------------------------------------------------

static int file_read(sqlite3_file *f, void *to, int size, sqlite3_int64 at) { // a page, or a part of one
  byte page[PAGE];
  decrypt((unsigned)(at / PAGE) + 1, page);
  memcpy(to, page + at % PAGE, (size_t)size);
  return SQLITE_OK;
}

static int file_size(sqlite3_file *f, sqlite3_int64 *size) {
  *size = (sqlite3_int64)pages * PAGE;
  return SQLITE_OK;
}

static int file_close(sqlite3_file *f) { return SQLITE_OK; }
static int file_control(sqlite3_file *f, int what, void *value) { return SQLITE_NOTFOUND; }
static int file_traits(sqlite3_file *f) { return SQLITE_IOCAP_IMMUTABLE; } // no locks, no writes, no look for a -wal

static int file_open(sqlite3_vfs *vfs, const char *name, sqlite3_file *f, int flags, int *flags_now) {
  static const sqlite3_io_methods methods = {
      .iVersion = 1,
      .xClose = file_close,
      .xRead = file_read,
      .xFileSize = file_size,
      .xFileControl = file_control,
      .xDeviceCharacteristics = file_traits,
  };
  static int opened;
  f->pMethods = NULL;
  if (flags & SQLITE_OPEN_MAIN_DB) opened++;
  // nothing is written, and there are no temporary files either: they would be readable
  if (!(flags & SQLITE_OPEN_READONLY) || !(flags & (SQLITE_OPEN_MAIN_DB | SQLITE_OPEN_MAIN_JOURNAL)) || opened > files)
    return SQLITE_CANTOPEN;
  if (opened > 1) { // FILE is the first; this is ARCHIVE
    vfs = sqlite3_vfs_find(NULL);
    return vfs->xOpen(vfs, name, f, flags, flags_now);
  }
  f->pMethods = &methods;
  return SQLITE_OK;
}

// ---- the answer ------------------------------------------------------------------------------------------------------

static void print_text(const byte *text, int size) {
  putchar_unlocked('"');
  for (int i = 0; i < size; i++) {
    if (text[i] < 32 || text[i] == '"' || text[i] == '\\') printf("\\u%04x", text[i]);
    else putchar_unlocked(text[i]);
  }
  putchar_unlocked('"');
}

static void print_value(sqlite3_stmt *rows, int i) {
  char real[40];
  const byte *value;
  switch (sqlite3_column_type(rows, i)) {
  case SQLITE_NULL:
    printf("null");
    break;
  case SQLITE_INTEGER:
    printf("%lld", sqlite3_column_int64(rows, i));
    break;
  case SQLITE_FLOAT:
    printf("%s", sqlite3_snprintf(sizeof real, real, "%!.17g", sqlite3_column_double(rows, i)));
    break;
  case SQLITE_TEXT:
    value = sqlite3_column_text(rows, i);
    print_text(value, sqlite3_column_bytes(rows, i));
    break;
  default:
    value = sqlite3_column_blob(rows, i);
    putchar('"');
    for (int b = 0; b < sqlite3_column_bytes(rows, i); b++) printf("%02X", value[b]);
    putchar('"');
  }
}

int main(int argc, char **argv) {
  files = argc - 1;
  char *line = NULL, *sql = NULL, wal_path[PATH_MAX];
  size_t room = 0, size, wal_size;
  getline(&line, &room, stdin);
  for (int i = 0; i < 64; i++) sscanf(line + 2 * i, "%2hhx", &keys[i / 32][i % 32]);
  room = 0;
  getdelim(&sql, &room, '\0', stdin);

  snprintf(wal_path, sizeof wal_path, "%s-wal", argv[1]);
  const byte *file = contents(argv[1], &size), *wal = contents(wal_path, &wal_size);
  find_pages(file, size, wal, wal_size);

  sqlite3_vfs vfs = *sqlite3_vfs_find(NULL); // macOS's own, except for opening a file
  vfs.zName = "encrypted";
  vfs.xOpen = file_open;
  sqlite3_vfs_register(&vfs, 0);
  sqlite3 *db;
  sqlite3_stmt *rows;
  const char *attach = argc > 2 ? sqlite3_mprintf("ATTACH %Q AS kept", argv[2]) : "";
  if (sqlite3_open_v2(argv[1], &db, SQLITE_OPEN_READONLY, vfs.zName) ||
      sqlite3_busy_timeout(db, 20000) || // a run may just be writing to ARCHIVE
      sqlite3_exec(db, "PRAGMA temp_store=MEMORY", NULL, NULL, NULL) || sqlite3_exec(db, attach, NULL, NULL, NULL) ||
      sqlite3_prepare_v2(db, sql, -1, &rows, NULL))
    STOP("%s", sqlite3_errmsg(db));

  int state, columns = sqlite3_column_count(rows);
  putchar('[');
  for (int row = 0; (state = sqlite3_step(rows)) == SQLITE_ROW; row++) {
    printf(row ? ",\n{" : "{");
    for (int i = 0; i < columns; i++) {
      const char *name = sqlite3_column_name(rows, i);
      if (i) putchar(',');
      print_text((const byte *)name, (int)strlen(name));
      putchar(':');
      print_value(rows, i);
    }
    putchar('}');
  }
  if (state != SQLITE_DONE) STOP("%s", sqlite3_errmsg(db));
  puts("]");
  return 0;
}
