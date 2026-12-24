/* semfiltro PROGRAMA [argumentos]: roda o programa sem o filtro que o PRoot usa para ser rápido.
 * Com o filtro, um rastreador que se liga ao programa por fora (strace -D) só vê as chamadas que o próprio
 * PRoot intercepta. O PRoot desliga o filtro, daí em diante, para o processo que pediu para ser rastreado. */
#include <signal.h>
#include <stdio.h>
#include <sys/ptrace.h>
#include <sys/wait.h>
#include <unistd.h>

static pid_t filho;
static void passa(int s) { if (filho > 0) kill(filho, s); }

int main(int argc, char **argv)
{
    int s = 0;
    if (argc < 2) return 2;
    filho = fork();
    if (filho < 0) { perror("semfiltro"); return 126; }
    if (!filho) {
        if (!ptrace(PTRACE_TRACEME, 0, 0, 0)) raise(SIGSTOP);
        execvp(argv[1], argv + 1);
        perror(argv[1]);
        return 127;
    }
    signal(SIGINT, SIG_IGN); signal(SIGQUIT, SIG_IGN);      /* o terminal já manda os dois ao programa */
    signal(SIGTERM, passa); signal(SIGHUP, passa);
    while (waitpid(filho, &s, 0) < 0) { }
    if (WIFSTOPPED(s)) {
        ptrace(PTRACE_DETACH, filho, 0, 0);
        while (waitpid(filho, &s, 0) < 0) { }
    }
    return WIFEXITED(s) ? WEXITSTATUS(s) : 128 + WTERMSIG(s);
}
