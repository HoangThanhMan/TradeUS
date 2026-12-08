// AppModule validates the environment as soon as it is imported.
process.env.JWT_SECRET ??= 'e2e-test-secret';
