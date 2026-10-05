import { INestApplication, ValidationPipe } from '@nestjs/common'
import { NestExpressApplication } from '@nestjs/platform-express'
import * as cookieParser from 'cookie-parser'
import { existsSync } from 'fs'
import { join, resolve } from 'path'
import { UncaughtExceptionsFilter } from './lib/pipe/uncaught-exceptions.filter'

/**
 * 실제 서버(main.ts)와 e2e 테스트가 같은 설정으로 앱을 띄우도록 공통 설정을 모은다.
 * 웹앱(ModubusWeb)은 모든 API를 /api 아래로 호출하므로, /api 접두사를 떼고 기존 라우트로 넘긴다
 * (기존 클라이언트가 쓰는 /bus, /user 같은 경로도 그대로 동작한다).
 */
export function configureApp(app: INestApplication): void {
  app.use((req: { url: string }, _res: unknown, next: () => void) => {
    if (req.url === '/api' || req.url.startsWith('/api/')) {
      req.url = req.url.slice('/api'.length) || '/'
    }
    next()
  })
  app.use(cookieParser())
  app.useGlobalPipes(new ValidationPipe())
  app.useGlobalFilters(new UncaughtExceptionsFilter())
  app.enableCors({
    origin: ['http://localhost:5173', 'https://modubus.jaemin-dev.store/'],
    credentials: true,
    allowedHeaders: ['*'],
    exposedHeaders: ['Authorization', 'Content-Type'],
    maxAge: 86400, // 1 day
  })
}

/** 빌드된 웹앱(ModubusWeb/dist)이 있으면 같은 서버에서 정적 파일로 서빙한다 (같은 출처라 CORS·쿠키 문제가 없다) */
export function serveWebApp(app: NestExpressApplication): string | null {
  // 빌드 결과(dist/main.js)와 소스 실행(src/main.ts) 모두 두 단계 위가 저장소들의 부모 폴더다
  const candidates = process.env.WEB_DIST_DIR
    ? [process.env.WEB_DIST_DIR]
    : [join(__dirname, '../../ModubusWeb/dist'), join(__dirname, '../../../ModubusWeb/dist')]
  const dir = candidates.map((c) => resolve(c)).find((c) => existsSync(join(c, 'index.html')))
  if (!dir) return null
  app.useStaticAssets(dir)
  return dir
}
