# Apps and workbench

Read this page to open and check existing applications, view dashboards, or find the app-building process and SDK documentation for an Agent.

<a name="use-an-existing-application"></a>

## Use existing applications and dashboards

- **Find an application**: open the **Application gallery**, search for the application, and enter it. Frequently used applications can be pinned to the **Personal workspace**, and recently visited entries also remain there.
- **View dashboards**: open **Dashboards** from the sidebar to view common business metrics. If you have questions about how a metric on a dashboard is defined, check its original definition under **Ontology manager → Capabilities → Metric Views**; see [Query and metrics](query-and-metrics.md) for details.
- **Understand how entries and panels divide the work**: an application uses an entry to determine the access path and who can get in; the panels mounted on the entry provide the actual interface content. The same panel can be referenced directly by multiple entries.

<a name="choose-the-authoring-reference"></a>

## Find app-building and SDK references

Application development details and the component list are maintained by the companion skill and the SDK-generated reference for the installed version; this page does not duplicate them. Before you start, go straight to the matching source:

| What you want to do | Where to look |
| --- | --- |
| Create an application, migrate old pages, or review the preview and publishing flow | [App Builder skill](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-app-builder/SKILL.md) |
| Choose a base component, or check which property configurations a component supports | Follow the [App Builder guide](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-app-builder/GUIDE.md) to read the component reference generated from the installed SDK |
| Bind a query, metric, or business action to a projection on a panel | Use the target domain's author identity to find available capabilities via [business capability discovery](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-app-builder/GUIDE.md#discover-and-save-business-capabilities) in the guide |

After publishing the application per [check, preview, and publish](https://github.com/ontomato-ai/Ontomato/blob/develop/agent-skills/ontomato-app-builder/GUIDE.md#check-preview-and-publish) in the guide, do not check it only with the author account. Open the entry from the **Application gallery** as a real target reader and confirm that the data display and permission boundaries match expectations.
