// Passed to ConfigModule.forRoot({ validate }), which runs while AppModule is
// being imported: a bad environment stops the process before anything listens,
// instead of the service starting with a secret anyone reading the repo knows.
const REQUIRED = ['JWT_SECRET'] as const;

// .env.example ships values like CHANGE_ME_jwt_secret_...; copying the file
// without editing it must not produce a working deployment.
const PLACEHOLDER_PREFIX = 'CHANGE_ME';

export function validateEnv(
  config: Record<string, unknown>,
): Record<string, unknown> {
  const problems: string[] = [];

  for (const name of REQUIRED) {
    const value = config[name];
    if (typeof value !== 'string' || value.trim() === '') {
      problems.push(`${name} is not set`);
    } else if (value.startsWith(PLACEHOLDER_PREFIX)) {
      problems.push(`${name} still holds the placeholder from .env.example`);
    }
  }

  if (problems.length > 0) {
    throw new Error(`Invalid environment: ${problems.join('; ')}`);
  }
  return config;
}
