import { NgModule } from '@angular/core';
import { CommonModule } from '@angular/common';
import { RouterModule } from '@angular/router';
import { DropdownModule } from '../dropdown/dropdown.module';
import { CdmViewComponent } from './cdm-view.component';
import { CdmHomeComponent } from './cdm-home.component';

/** State 017: CDM lifecycle views (`/cdm`, `/cdm/:kind/:id`). */
@NgModule({
    declarations: [CdmViewComponent, CdmHomeComponent],
    imports: [CommonModule, RouterModule, DropdownModule],
    exports: [CdmViewComponent, CdmHomeComponent]
})
export class CdmModule { }
