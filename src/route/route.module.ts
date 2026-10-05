import { Module } from '@nestjs/common'
import { JwtModule } from '@nestjs/jwt'
import { JwtStrategy } from 'src/lib/strategy/jwt.strategy'
import { JwtAuthGuard } from 'src/lib/guard/jwt-auth.guard'
import { RouteController } from './route.controller'
import { RouteService } from './route.service'

@Module({
  controllers: [RouteController],
  providers: [RouteService, JwtStrategy, JwtAuthGuard],
  imports: [
    JwtModule.register({
      secret: process.env.JWT_SECRET,
      signOptions: { expiresIn: '10m' },
    }),
  ],
})
export class RouteModule {}
