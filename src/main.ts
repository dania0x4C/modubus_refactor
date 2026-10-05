import { NestFactory } from '@nestjs/core'
import { NestExpressApplication } from '@nestjs/platform-express'
import { Logger } from '@nestjs/common'
import { AppModule } from './app.module'
import * as dotenv from 'dotenv'
import { configureApp, serveWebApp } from './app.setup'

async function bootstrap() {
  const app = await NestFactory.create<NestExpressApplication>(AppModule)
  dotenv.config()
  configureApp(app)
  const webDir = serveWebApp(app)
  if (webDir) new Logger('Bootstrap').log(`웹앱 서빙: ${webDir}`)
  await app.listen(Number(process.env.PORT ?? 3000))
}
bootstrap()
