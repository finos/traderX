import { Routes } from '@angular/router';
import { AboutComponent } from './about/about.component';
import { StatusComponent } from './status/status.component';
import { AccountComponent } from './accounts/account.component';
import { PageNotFoundComponent } from './page-not-found.component';
import { TradeComponent } from './trade/trade.component';
import { OrderAdminComponent } from './admin/order-admin.component';
import { CdmHomeComponent } from './cdm/cdm-home.component';
import { CdmViewComponent } from './cdm/cdm-view.component';

export const routes: Routes = [
    { path: 'about', component: AboutComponent },
    { path: 'status', component: StatusComponent },
    { path: 'trade', component: TradeComponent },
    { path: 'account', component: AccountComponent },
    { path: 'admin', component: OrderAdminComponent },
    { path: 'cdm', component: CdmHomeComponent },
    { path: 'cdm/:kind/:id', component: CdmViewComponent },
    { path: '', redirectTo: '/trade', pathMatch: 'full' },
    { path: '**', component: PageNotFoundComponent }
];
