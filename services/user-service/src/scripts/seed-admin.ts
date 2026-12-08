// Creates the admin account, or promotes an existing account to admin.
//
//   ADMIN_EMAIL=... ADMIN_PASSWORD=... [ADMIN_USERNAME=...] npm run seed:admin
//
// The credentials come from the environment only: nothing is hardcoded and the
// password is never printed.

import { NestFactory } from '@nestjs/core';
import { NotFoundException } from '@nestjs/common';
import { AppModule } from '../app.module';
import { UsersService } from '../users/users.service';
import { UserRole } from '@tradeus/shared-types';

const MIN_PASSWORD_LENGTH = 12;

function readCredentials() {
  const email = process.env.ADMIN_EMAIL?.trim();
  const password = process.env.ADMIN_PASSWORD;
  const username = process.env.ADMIN_USERNAME?.trim() || 'admin';

  const problems: string[] = [];
  if (!email) problems.push('ADMIN_EMAIL is not set');
  if (!password) problems.push('ADMIN_PASSWORD is not set');
  else if (password.length < MIN_PASSWORD_LENGTH) {
    problems.push(`ADMIN_PASSWORD must be at least ${MIN_PASSWORD_LENGTH} characters`);
  }
  if (problems.length > 0) {
    throw new Error(problems.join('; '));
  }
  return { email: email!, password: password!, username };
}

function idOf(user: unknown): string {
  return String((user as { _id: unknown })._id);
}

async function seedAdmin(): Promise<void> {
  const { email, password, username } = readCredentials();

  // Nest's own bootstrap logs are noise for a one-off script.
  const app = await NestFactory.createApplicationContext(AppModule, {
    logger: ['error', 'warn'],
  });

  try {
    const usersService = app.get(UsersService);
    const findUser = () =>
      usersService.findByEmail(email).catch((error) => {
        if (error instanceof NotFoundException) return null;
        throw error;
      });

    let user = await findUser();
    const created = user === null;
    if (created) {
      // create() always stores role USER; the promotion below makes it admin.
      await usersService.create({ email, password, username });
      user = await findUser();
    }

    await usersService.updateRole(idOf(user), UserRole.ADMIN);
    console.log(
      created
        ? `Created admin user ${email}`
        : `Promoted existing user ${email} to admin`,
    );
  } finally {
    await app.close();
  }
}

seedAdmin().catch((error: Error) => {
  console.error(`seed-admin failed: ${error.message}`);
  process.exit(1);
});
