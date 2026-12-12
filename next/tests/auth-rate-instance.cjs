require('reflect-metadata');
const { Module } = require('@nestjs/common');
const { NestFactory } = require('@nestjs/core');
const { AuthController, AuthGuard } = require('../dist/api/apps/api/src/auth.js');
const { Database } = require('../dist/api/apps/api/src/db.js');

class AuthRateTestModule {}
Module({controllers: [AuthController], providers: [AuthGuard, Database]})(AuthRateTestModule);
NestFactory.create(AuthRateTestModule, {logger: false}).then(async app => {
  await app.listen(0, '127.0.0.1');
  process.once('message', async () => {
    await app.close();
    process.disconnect();
  });
  process.send(app.getHttpServer().address().port);
}).catch(() => process.exitCode = 1);
