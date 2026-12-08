import { validateEnv } from './env.validation';

describe('validateEnv', () => {
  it('accepts a configured secret', () => {
    const config = { JWT_SECRET: 'a-real-secret' };
    expect(validateEnv(config)).toBe(config);
  });

  it.each([
    ['missing', {}],
    ['empty', { JWT_SECRET: '' }],
    ['blank', { JWT_SECRET: '   ' }],
  ])('rejects a %s JWT_SECRET', (_label, config) => {
    expect(() => validateEnv(config)).toThrow('JWT_SECRET is not set');
  });

  it('rejects the .env.example placeholder', () => {
    expect(() =>
      validateEnv({ JWT_SECRET: 'CHANGE_ME_jwt_secret_at_least_32_chars' }),
    ).toThrow('placeholder');
  });
});
