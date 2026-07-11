import { Module } from '@nestjs/common'
import { HelpRequestController } from './help-request.controller'
import { HelpRequestService } from './help-request.service'
import { JwtModule } from '@nestjs/jwt'
import { JwtStrategy } from 'src/lib/strategy/jwt.strategy'
import { JwtAuthGuard } from 'src/lib/guard/jwt-auth.guard'

@Module({
  controllers: [HelpRequestController],
  providers: [HelpRequestService, JwtStrategy, JwtAuthGuard],
  imports: [
    JwtModule.register({
      secret: process.env.JWT_SECRET,
      signOptions: { expiresIn: '10m' },
    }),
  ],
})
export class HelpRequestModule {}
