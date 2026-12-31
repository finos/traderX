import { Module } from '@nestjs/common';
import { StocksController } from './stocks.controller';
import { CDM_FETCH, CdmFetch, StocksService } from './stocks.service';

const globalFetch: CdmFetch = (input, init) => fetch(input, init);

@Module({
  controllers: [StocksController],
  providers: [StocksService, { provide: CDM_FETCH, useValue: globalFetch }],
  exports: [StocksService],
})
export class StocksModule {}
