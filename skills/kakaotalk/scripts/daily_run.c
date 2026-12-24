// The program that launchd keeps running for automatic saving. All it does is run `kakaotalk.py daily`.
// macOS gives permissions to programs, and it never even asks for Apple's own Python: it just refuses. With a program of
// its own the user sees its name. The answer counts for as long as this program runs, and after a new start macOS asks
// again: so it only ends when it is told to, or long after Python did.
//   PROGRAM TEXT    what the user is told when Python has ended by itself, in their language
#include <errno.h>
#include <signal.h>
#include <spawn.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;
static volatile pid_t child;
static volatile sig_atomic_t ended;

static void end(int signal) {
  ended = 1;
  if (child > 0) kill(child, signal);
}

static void run(char *const command[]) {
  pid_t pid;
  if (posix_spawn(&pid, command[0], NULL, NULL, command, environ)) return;
  child = pid;
  if (ended) kill(pid, SIGTERM); // it came when there was no child yet
  while (waitpid(pid, NULL, 0) < 0 && errno == EINTR) {
  }
  child = 0;
}

int main(int argc, char **argv) {
  signal(SIGTERM, end);
  run((char *[]){"/usr/bin/python3", "-I", SCRIPT, "daily", NULL});
  if (!ended && argc > 1) {
    // Apple's command line tools are gone, or the copy of the code is damaged: nobody else can say so
    run((char *[]){"/usr/bin/osascript", "-e", "on run a", "-e",
                   "display notification (item 1 of a) with title \"KakaoTalk\"", "-e", "end run", argv[1], NULL});
  }
  // launchd starts it again when it ends. By the clock on the wall, because sleep() stands still while the Mac sleeps.
  for (time_t until = time(NULL) + 20 * 3600; !ended && time(NULL) < until;) sleep(600);
  return 0;
}
