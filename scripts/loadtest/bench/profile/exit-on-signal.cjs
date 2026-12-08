// Preloaded with `node -r` when profiling. --cpu-prof writes its profile on
// process exit, but a process killed by SIGTERM/SIGINT never runs exit, so turn
// the signal into a normal exit.
for (const sig of ['SIGTERM', 'SIGINT']) {
  process.on(sig, () => process.exit(0));
}
