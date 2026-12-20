// Panel module for the Gewu data-sync panel. The projection binds its data and named operations; the panel
// module holds no synchronization credential and makes no API requests of its own.
import { mountPanel, usePanelContext } from '@ontomato/sdk/panel'

await mountPanel({
  setup() {
    usePanelContext()
    return {}
  },
})
