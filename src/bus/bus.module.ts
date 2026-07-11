import { Logger, Module } from '@nestjs/common'
import { BusController } from './bus.controller'
import { BusService } from './bus.service'
import { LocationSearchApiModule } from 'src/api/location-search-api/location-search-api.module'
import { ApiModule } from 'src/api/bus-stop-api/bus-stop-api.module'
import { OdsayApiModule } from 'src/api/odsay-api/odsay-api.module'
import { NodeApiModule } from 'src/api/node-api/node-api.module'
import { DriverModule } from 'src/driver/driver.module'
import { JwtModule } from '@nestjs/jwt'
import { JwtStrategy } from 'src/lib/strategy/jwt.strategy'
import { JwtAuthGuard } from 'src/lib/guard/jwt-auth.guard'

@Module({
  controllers: [BusController],
  providers: [BusService, Logger, JwtStrategy, JwtAuthGuard],
  imports: [
    LocationSearchApiModule,
    ApiModule,
    OdsayApiModule,
    NodeApiModule,
    DriverModule,
    JwtModule.register({
      secret: process.env.JWT_SECRET,
      signOptions: { expiresIn: '10m' },
    }),
  ],
})
export class BusModule {}
