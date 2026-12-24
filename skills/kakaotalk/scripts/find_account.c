// Finds the user's own KakaoTalk account number. The Mac app keeps only the SHA-512 of that number in its settings,
// and the number is needed to open the user's message database.
//   find_account     stdin: one or more SHA-512 (hex), one on a line; stdout: each number as soon as it is found
#include <CommonCrypto/CommonDigest.h>
#include <dispatch/dispatch.h>
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

#define MOST 16
#define BLOCK 1000000LL
#define BLOCKS 4300 // account numbers are below 4.3 billion

static unsigned char want[MOST][CC_SHA512_DIGEST_LENGTH];
static int wanted;
static atomic_int left;

int main(void) {
  char line[2 * CC_SHA512_DIGEST_LENGTH + 2];
  for (; wanted < MOST && fgets(line, sizeof line, stdin); wanted++) {
    for (int i = 0; i < CC_SHA512_DIGEST_LENGTH; i++) sscanf(line + 2 * i, "%2hhx", &want[wanted][i]);
  }
  atomic_store(&left, wanted);
  dispatch_apply(BLOCKS, dispatch_get_global_queue(QOS_CLASS_USER_INITIATED, 0), ^(size_t block) {
    if (atomic_load(&left) <= 0) return;
    unsigned char hash[CC_SHA512_DIGEST_LENGTH];
    char text[24];
    int size = snprintf(text, sizeof text, "%lld", (long long)block * BLOCK);
    for (long long n = block * BLOCK, end = n + BLOCK; n < end; n++) {
      CC_SHA512(text, (CC_LONG)size, hash);
      for (int w = 0; w < wanted; w++) {
        if (memcmp(hash, want[w], sizeof hash) == 0) {
          printf("%lld\n", n);
          fflush(stdout);
          atomic_fetch_sub(&left, 1);
        }
      }
      int i = size - 1; // the next number, counted up in place: much faster than printing it again
      while (i >= 0 && text[i] == '9') text[i--] = '0';
      if (i >= 0) {
        text[i]++;
      } else {
        memmove(text + 1, text, (size_t)size + 1);
        text[0] = '1';
        size++;
      }
    }
  });
  return 0;
}
