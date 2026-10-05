import { Module } from '@nestjs/common'
import { JwtModule } from '@nestjs/jwt'
import { JwtStrategy } from 'src/lib/strategy/jwt.strategy'
import { JwtAuthGuard } from 'src/lib/guard/jwt-auth.guard'
import { TrafficController } from './traffic.controller'
import { TrafficService } from './traffic.service'

@Module({
  controllers: [TrafficController],
  providers: [TrafficService, JwtStrategy, JwtAuthGuard],
  exports: [TrafficService],
  imports: [
    JwtModule.register({
      secret: process.env.JWT_SECRET,
      signOptions: { expiresIn: '10m' },
    }),
  ],
})
export class TrafficModule {}
