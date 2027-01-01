import { lazy, useEffect, type ComponentType } from "react";
import styles from "./App.module.css";
import { Footer } from "./components/Footer";
import { PageLoader } from "./components/PageLoader";
import { Sidebar } from "./components/Sidebar";
import { AuthProvider } from "./contexts/AuthContext";
import { SITUATION_GUIDES } from "./data/situationGuides";
import { AccountPage } from "./pages/AccountPage";
import { BrowseByActPage } from "./pages/BrowseByActPage";
import { CognizabilityPage } from "./pages/CognizabilityPage";
import { ComplaintPage } from "./pages/ComplaintPage";
import { MyComplaintsPage } from "./pages/MyComplaintsPage";
import { NewsPage } from "./pages/NewsPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { PrivacyPage } from "./pages/PrivacyPage";
import { QueryPage } from "./pages/QueryPage";
import { RightsOnArrestPage } from "./pages/RightsOnArrestPage";
import { SectionLookupPage } from "./pages/SectionLookupPage";
import { SituationGuideDetail } from "./pages/SituationGuideDetail";
import { SituationGuidesPage } from "./pages/SituationGuidesPage";
import { TermsPage } from "./pages/TermsPage";
import { guidePath, PATHS, usePath } from "./utils/router";

// In its own file: it brings the map library and the list of stations, which
// no other page needs (FE-10).
const PoliceStationsPage = lazy(() =>
  import("./pages/PoliceStationsPage").then((m) => ({ default: m.PoliceStationsPage })),
);

const SITE_TITLE = "CaseIQ — Indian Law, Cited";

// Terms, Privacy and Account are not in the sidebar's list of pages
// (NAV_ITEMS is a deliberate, curated list -- see
// docs/caseiq-industry-readiness.md); the footer links to them. Past
// complaints are reached from the Account and File a complaint pages.
const PAGES = new Map<string, { title: string; Page: ComponentType }>([
  [PATHS.ask, { title: "", Page: QueryPage }],
  [PATHS.lookup, { title: "Look up a section", Page: SectionLookupPage }],
  [PATHS.browse, { title: "Browse by act", Page: BrowseByActPage }],
  [PATHS.arrest, { title: "Arrest & bail", Page: CognizabilityPage }],
  [PATHS.rights, { title: "Your rights on arrest", Page: RightsOnArrestPage }],
  [PATHS.guides, { title: "Situation guides", Page: SituationGuidesPage }],
  [PATHS.complaint, { title: "File a complaint", Page: ComplaintPage }],
  [PATHS.myComplaints, { title: "Your past complaints", Page: MyComplaintsPage }],
  [PATHS.news, { title: "News", Page: NewsPage }],
  [PATHS.stations, { title: "Nearby stations", Page: PoliceStationsPage }],
  [PATHS.account, { title: "Account", Page: AccountPage }],
  [PATHS.privacy, { title: "Privacy Policy", Page: PrivacyPage }],
  [PATHS.terms, { title: "Terms of Use", Page: TermsPage }],
]);
for (const guide of SITUATION_GUIDES) {
  PAGES.set(guidePath(guide.slug), {
    title: guide.navLabel,
    Page: () => <SituationGuideDetail guide={guide} />,
  });
}
const NOT_FOUND = { title: "Page not found", Page: NotFoundPage };

function App() {
  const path = usePath();
  const { title, Page } = PAGES.get(path) ?? NOT_FOUND;

  useEffect(() => {
    document.title = title ? `${title} — CaseIQ` : SITE_TITLE;
  }, [title]);

  return (
    <AuthProvider>
      <div className={styles.shell}>
        <Sidebar />
        <main className={styles.content}>
          <PageLoader key={path}>
            <Page />
          </PageLoader>
          <Footer />
        </main>
      </div>
    </AuthProvider>
  );
}

export default App;
