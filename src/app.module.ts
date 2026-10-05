import { Module } from '@nestjs/common'
import { AppController } from './app.controller'
import { AppService } from './app.service'
import { UserModule } from './user/user.module'
import { BusModule } from './bus/bus.module'
import { PrismaModule } from './prisma/prisma.module'
import { DriverModule } from './driver/driver.module'
import { NodeApiModule } from './api/node-api/node-api.module'
import { LocationSearchApiModule } from './api/location-search-api/location-search-api.module'
import { OdsayApiModule } from './api/odsay-api/odsay-api.module'
import { HelpRequestModule } from './help-request/help-request.module'
import { RouteModule } from './route/route.module'
import { TrafficModule } from './traffic/traffic.module'

@Module({
  imports: [
    UserModule,
    BusModule,
    PrismaModule,
    DriverModule,
    NodeApiModule,
    LocationSearchApiModule,
    OdsayApiModule,
    HelpRequestModule,
    RouteModule,
    TrafficModule,
  ],
  controllers: [AppController],
  providers: [AppService],
})
export class AppModule {}
