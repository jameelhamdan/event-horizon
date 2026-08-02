import type { Language } from "../contexts/LanguageContext"
import constants from "@/constants"

export interface UIStrings {
  about: string
  newsletter: string
  subscribe: string
  filter6h: string
  filter24h: string
  filter7d: string
  filter30d: string
  events: string
  loading: string
  noEvents: string
  showArticles: string
  hideArticles: string
  mapTab: string
  listTab: string
  briefingsTab: string
  tabMarkets: string
  tabForecasts: string
  tabEvents: string
  dateFrom: string
  dateTo: string
  clearDateRange: string
  topicHistoryTitle: string
  topicHistoryEmpty: string
  allMonths: string
  notams: string
  earthquakes: string
  locations: string
  minutesAgo: (n: number) => string
  hoursAgo: (n: number) => string
  daysAgo: (n: number) => string
  justNow: string
  articleCount: (n: number, sources?: string[]) => string
  eventCount: (n: number) => string
  subscribeTitle: string
  subscribeTagline: string
  checkEmailConfirm: string
  subscribingLabel: string
  markets: string
  symbolCol: string
  priceCol: string
  changeCol: string
  noDataYet: string
  streamKeys: {
    stock: string
    crypto: string
    commodity: string
    forex: string
    bond: string
    index: string
  }
  pastBriefings: string
  selectBriefing: string
  noBriefingsYet: string
  back: string
  imageCredit: string
  openSourceRealtime: string
  aboutHeroTagline: string
  aboutWhatWeDoTitle: string
  aboutWhatWeDo: string
  aboutLegendTitle: string
  aboutContactTitle: string
  aboutContactFooter: string
  contactLabelGeneral: string
  contactLabelData: string
  contactLabelPress: string
  contactNoteData: string
  contactNotePress: string
  categoryDescs: Record<string, string>
  privacyPageTitle: string
  termsPageTitle: string
  lastUpdated: string
  termsLink: string
  privacyLink: string
  cookies: {
    accept: string
    decline: string
    message: string
  }
  // Controls / tooltips
  hideSidebar: string
  showSidebar: string
  clearTimeFilter: string
  clearTopicFilter: string
  switchToArabic: string
  switchToEnglish: string
  noEventsFiltered: string
  // Forecast panel (event-fused symbol prediction)
  marketForecasts: string
  noForecasts: string
  forecastPlaceholderNote: string
  forecastNote: string
  forecastHorizon1d: string
  forecastHorizon5d: string
  forecastProbUp: string
  forecastAccuracy: string
  forecastNoModel: string
  forecastProjection: string
  forecastHistory: string
  // Nav + Markets page
  navMap: string
  navMarkets: string
  navDemo: string
  // Demo tab
  demoHeroTitle: string
  demoHeroTagline: string
  demoSection1Title: string
  demoSection1Body: string
  demoSection2Title: string
  demoSection2Body: string
  demoSection3Title: string
  demoSection3Body: string
  demoSection4Title: string
  demoSection4Body: string
  demoCtaMap: string
  demoCtaMarkets: string
  demoCtaNewsletter: string
  eventsImpactHeatmap: string
  mostImpacted: string
  heatmapNet: string
  heatmapEmpty: string
  heatmapUp: string
  heatmapDown: string
  eventCountLabel: string
  // Indicator relationship visualisations (Markets page)
  indicatorsCompare: string
  indicatorsCompareNote: string
  causeEffectCategoriesTitle: string
  causeEffectTopicsTitle: string
  causeEffectNote: string
  causeEffectEmpty: string
  causeLabel: string
  effectLabel: string
  // Why-is-it-moving panel
  whyMovingTitle: string
  whyMovingNet: string
  whyMovingUp: string
  whyMovingDown: string
  whyMovingEmpty: string
  whyMovingArticles: string
  // Explain-this-move click interaction (chart)
  spikeExplainTitle: string
  spikeExplainClose: string
  spikeExplainHint: string
  // Move alerts
  alertSubscribeButton: string
  alertSubscribeTitle: string
  alertThresholdLabel: string
  alertSubscribing: string
  // News-pressure pane + gauge
  pressureTitle: string
  pressureNote: string
  pressureEmpty: string
  pressureRangeCap: string
  pressureNet: string
  pressureSentiment: string
  gaugeTitle: string
  gaugeQuiet: string
  gaugeNormal: string
  gaugeElevated: string
  gaugeIntense: string
  // Forecast track record
  trackRecordTitle: string
  trackRecordBaseline: string
  trackRecordRecent: string
  trackRecordNote: string
  trackRecordBrier: string
  trackRecordScored: string
  // Sentiment vs return scatter
  scatterTitle: string
  scatterNote: string
  scatterNotEnough: string
  // Price-chart event markers
  markerLegend: string
  // Date range filter
  rangeLabel: string
  range1d: string
  range1w: string
  range1m: string
  range3m: string
  range1y: string
  range5y: string
  // Markets dashboard
  watchlist: string
  moversTitle: string
  moversGainers: string
  moversLosers: string
  moversVolatile: string
  symbolSelectPrompt: string
  symbolRangeHigh: string
  symbolRangeLow: string
  symbolRangeChange: string
  // Symbol browser + forecast explainer
  symbolBrowser: string
  symbolBrowserNote: string
  groupTopStock: string
  groupTopCrypto: string
  groupResource: string
  groupForex: string
  groupBond: string
  groupIndex: string
  groupOther: string
  forecastInfoTitle: string
  forecastInfoHow: string
  forecastInfoSymbols: string
  forecastInfoHorizons: string
  forecastInfoRouter: string
  forecastInfoAccuracy: string
  // Price chart
  priceVolume: string
  priceNoHistory: string
  sentBullish: string
  sentBearish: string
  sentNeutral: string
  affectedIndicators: string
  magnitudeBuckets: Record<string, string>
  volatilityBuckets: Record<string, string>
  reliabilityLabels: Record<string, string>
  // Map — static point labels
  pointTypeLabels: Record<string, string>
  mapTimezone: string
  mapCurrency: string
  mapWebsite: string
  mapProducts: string
  mapPortType: string
  mapTeuRankLabel: string
  mapTeuRank: (rank: string | number) => string
  // Map overlays
  notamUntil: string
  earthquakeTsunami: string
  earthquakeDepth: string
  // Newsletter
  invalidDateInUrl: string
  couldNotLoadNewsletter: string
  // Confirm page
  confirmSubscriptionTitle: string
  confirmingSubscription: string
  invalidConfirmLink: string
  subscriptionConfirmed: string
  youreSubscribed: string
  confirmationFailed: string
  goToLiveMap: string
  backToLiveMap: string
  somethingWentWrong: string
  // Unsubscribe page
  unsubscribeTitle: string
  processingUnsubscribe: string
  alreadyUnsubscribed: string
  unsubscribed: string
  notOnMailingList: string
  removedFromList: string
  invalidLink: string
  invalidUnsubscribeLink: string
}

export const UI: Record<Language, UIStrings> = {
  en: {
    about: "About",
    newsletter: "Newsletter",
    subscribe: "Subscribe",
    filter6h: "6h",
    filter24h: "24h",
    filter7d: "7d",
    filter30d: "30d",
    events: "events",
    loading: "Loading…",
    noEvents: "No events found.",
    showArticles: "Show articles ▾",
    hideArticles: "Hide articles ▴",
    mapTab: "Map",
    listTab: "Events",
    briefingsTab: "Briefings",
    tabMarkets: "Markets",
    tabForecasts: "Forecasts",
    tabEvents: "Events",
    dateFrom: "From date",
    dateTo: "To date",
    clearDateRange: "Clear date range",
    topicHistoryTitle: "Past topics",
    topicHistoryEmpty: "No topics for this period",
    allMonths: "All months",
    notams: "NOTAMs",
    earthquakes: "Earthquakes",
    locations: "Locations",
    minutesAgo: (n) => `${n}m ago`,
    hoursAgo: (n) => `${n}h ago`,
    daysAgo: (n) => `${n}d ago`,
    justNow: "just now",
    articleCount: (n, sources) => {
      if (sources && sources.length > 0) {
        const first = sources[0]
        const rest = n - 1
        return rest > 0 ? `${first} and ${rest} more` : first
      }
      return `${n} article${n !== 1 ? "s" : ""}`
    },
    eventCount: (n) => `${n} event${n !== 1 ? "s" : ""}`,
    subscribeTitle: "Daily Briefings",
    subscribeTagline: "Get the day's top conflict intelligence in your inbox.",
    checkEmailConfirm: "Check your email to confirm.",
    subscribingLabel: "Subscribing…",
    markets: "Markets",
    symbolCol: "Symbol",
    priceCol: "Price",
    changeCol: "Chg%",
    noDataYet: "No data yet",
    streamKeys: {
      stock: "Stocks",
      crypto: "Crypto",
      commodity: "Commodities",
      forex: "Forex",
      bond: "Bonds",
      index: "Indices",
    },
    pastBriefings: "Past briefings",
    selectBriefing: "Select a briefing on the left to read.",
    noBriefingsYet: "No newsletters published yet.",
    back: "← Back",
    imageCredit: "Image:",
    openSourceRealtime: "Open-source · Real-time",
    aboutHeroTagline:
      "A real-time intelligence platform that turns raw news into a global conflict picture.",
    aboutWhatWeDoTitle: "What we do",
    aboutWhatWeDo:
      `${constants.APP_NAME} monitors hundreds of news sources — wire feeds, RSS, and regional outlets — and uses natural language processing to extract, classify, and geolocate events as they happen. The result is an interactive live map where you can explore ongoing conflicts, protests, disasters, and political developments anywhere in the world.`,
    aboutLegendTitle: "Category legend",
    aboutContactTitle: "Contact",
    aboutContactFooter:
      `${constants.APP_NAME} is a small independent project. We aim to respond within 48 hours but cannot guarantee replies to every message. For urgent operational matters, include "URGENT" in the subject line.`,
    contactLabelGeneral: "General enquiries",
    contactLabelData: "Source & data requests",
    contactLabelPress: "Press & media",
    contactNoteData:
      "Want us to track a specific region, outlet, or news feed? Send us the details.",
    contactNotePress:
      "For media use of our data or map embeds, please reach out before publishing.",
    categoryDescs: {
      conflict: "Armed clashes, military operations, airstrikes",
      protest: "Demonstrations, civil unrest, strikes",
      disaster: "Natural disasters, industrial accidents",
      political: "Elections, diplomacy, government decisions",
      economic: "Sanctions, market events, trade disruptions",
      crime: "High-profile crime, organized crime, arrests",
      general: "Other noteworthy events",
    },
    privacyPageTitle: "Privacy Policy",
    termsPageTitle: "Terms of Service",
    lastUpdated: "Last updated:",
    termsLink: "Terms of Service",
    privacyLink: "Privacy Policy",
    cookies: {
      accept: "Accept cookies",
      decline: "Decline",
      message:
        "We use cookies to analyse site traffic via Google Analytics. No personal data is collected without your consent.",
    },
    hideSidebar: "Hide sidebar",
    showSidebar: "Show sidebar",
    clearTimeFilter: "Clear time filter",
    clearTopicFilter: "Clear topic filter",
    switchToArabic: "Switch to Arabic",
    switchToEnglish: "Switch to English",
    noEventsFiltered: "No events match the current filters.",
    sentBullish: "bullish",
    sentBearish: "bearish",
    sentNeutral: "neutral",
    marketForecasts: "Market Forecasts",
    noForecasts: "No forecasts available",
    forecastPlaceholderNote: "Event-fused predictions — direction from news + price history.",
    forecastNote: "Event-fused predictions — direction from news + price history.",
    forecastHorizon1d: "1 day",
    forecastHorizon5d: "5 days",
    forecastProbUp: "P(up)",
    forecastAccuracy: "Accuracy",
    forecastNoModel: "No forecasts yet — backfill prices and train the model.",
    forecastProjection: "Projection",
    forecastHistory: "History",
    navMap: "Map",
    navMarkets: "Markets",
    navDemo: "Demo",
    demoHeroTitle: "See it work",
    demoHeroTagline: "A quick tour of how Event Horizon turns a news event into a market explanation — live, on real data.",
    demoSection1Title: "1. A live market, explained",
    demoSection1Body: "Every routed news event shows up as a ▲▼ marker on the price line. Click any point on the chart to open \"Explain this move\" and see exactly which events were driving it at that moment.",
    demoSection2Title: "2. Why is it moving right now?",
    demoSection2Body: "The pressure gauge below aggregates every recently routed event into one net signal — the same decay-weighted score the forecasting model itself uses, so what you see is what it sees.",
    demoSection3Title: "3. It shows up in your inbox too",
    demoSection3Body: "The daily newsletter now includes a \"Markets Moved by Today's News\" section — the day's biggest movers, each with a one-sentence rationale, generated from the same forecasts shown here.",
    demoSection4Title: "4. Get notified the moment it happens",
    demoSection4Body: "Set a move-alert threshold on any symbol (see the \"Alert me\" button above) and get an email the moment it's crossed — bundled with the event(s) likely responsible.",
    demoCtaMap: "Explore the live map",
    demoCtaMarkets: "Open the full markets dashboard",
    demoCtaNewsletter: "Read today's newsletter",
    eventsImpactHeatmap: "Event Impact on Markets",
    mostImpacted: "Most-impacted indicators",
    heatmapNet: "Net event pressure by category",
    heatmapEmpty: "No weighted events in this window",
    heatmapUp: "upward pressure",
    heatmapDown: "downward pressure",
    eventCountLabel: "events",
    indicatorsCompare: "Indicator performance",
    indicatorsCompareNote: "Daily close, rebased to 0% at window start — shows how indicators move against each other.",
    causeEffectCategoriesTitle: "Event categories → effect",
    causeEffectTopicsTitle: "Event topics → effect",
    causeEffectNote: "How recent events press on each market indicator. Edge thickness = strength, colour = direction.",
    causeEffectEmpty: "No weighted events to map in this window",
    causeLabel: "Events",
    effectLabel: "Effects",
    whyMovingTitle: "Why is it moving?",
    whyMovingNet: "Net news pressure",
    whyMovingUp: "pushing up",
    whyMovingDown: "pushing down",
    whyMovingEmpty: "No significant news pressure on this indicator in this window.",
    whyMovingArticles: "articles",
    spikeExplainTitle: "Explain this move",
    spikeExplainClose: "Close",
    spikeExplainHint: "Click a point on the chart to see what was driving it.",
    alertSubscribeButton: "Alert me",
    alertSubscribeTitle: "Move alert",
    alertThresholdLabel: "Notify me on a move of",
    alertSubscribing: "Subscribing…",
    pressureTitle: "News pressure vs price",
    pressureNote: "Daily net event weight routed to this indicator (bars) and financial sentiment (line), on the same timeline as the price chart above.",
    pressureEmpty: "No routed news events for this indicator in this window.",
    pressureRangeCap: "Shown for the most recent 90 days.",
    pressureNet: "Net weight",
    pressureSentiment: "Sentiment",
    gaugeTitle: "News pressure",
    gaugeQuiet: "Quiet",
    gaugeNormal: "Normal",
    gaugeElevated: "Elevated",
    gaugeIntense: "Intense",
    trackRecordTitle: "Forecast track record",
    trackRecordBaseline: "coin-flip baseline",
    trackRecordRecent: "Recent forecasts",
    trackRecordNote: "Forecasts measure the news→market link — they are not investment advice.",
    trackRecordBrier: "Brier score (lower = better calibrated)",
    trackRecordScored: "scored",
    scatterTitle: "Sentiment vs return",
    scatterNote: "Weekly financial sentiment of routed events vs the realized weekly return. A weak fit is the honest, expected finding.",
    scatterNotEnough: "Not enough overlapping event and price history yet.",
    markerLegend: "▲▼ news events routed to this indicator",
    rangeLabel: "Range",
    range1d: "1D",
    range1w: "1W",
    range1m: "1M",
    range3m: "3M",
    range1y: "1Y",
    range5y: "5Y",
    watchlist: "Watchlist",
    moversTitle: "Movers",
    moversGainers: "Gainers",
    moversLosers: "Losers",
    moversVolatile: "Most volatile",
    symbolSelectPrompt: "Select a symbol to view its chart",
    symbolRangeHigh: "High",
    symbolRangeLow: "Low",
    symbolRangeChange: "Change",
    symbolBrowser: "All symbols",
    symbolBrowserNote: "Browse every tracked symbol by class; click one to see its history.",
    groupTopStock: "Top stocks",
    groupTopCrypto: "Top crypto",
    groupResource: "Resources",
    groupForex: "Forex",
    groupBond: "Bonds",
    groupIndex: "Indices",
    groupOther: "Other",
    forecastInfoTitle: "How forecasting works",
    forecastInfoHow:
      "Backfilled daily prices are the label; routed/labeled news events are features. A model learns whether events actually predict the forward return between two real price nodes.",
    forecastInfoSymbols: "Base symbols",
    forecastInfoHorizons: "Horizons: 1-day and 5-day forward returns.",
    forecastInfoRouter: "Event router",
    forecastInfoAccuracy: "Live directional accuracy",
    priceVolume: "Volume",
    priceNoHistory: "No price history",
    affectedIndicators: "Affected indicators",
    magnitudeBuckets: {
      strong_down: "Strong ↓",
      down: "Down",
      flat: "Flat",
      up: "Up",
      strong_up: "Strong ↑",
    },
    volatilityBuckets: {
      calm: "Calm",
      normal: "Normal",
      elevated: "Elevated",
    },
    reliabilityLabels: {
      high: "High",
      med: "Med",
      low: "Low",
    },
    pointTypeLabels: {
      exchange: "Stock Exchange",
      commodity_exchange: "Commodity Exchange",
      port: "Major Port",
      central_bank: "Central Bank",
    },
    mapTimezone: "Timezone",
    mapCurrency: "Currency",
    mapWebsite: "Website",
    mapProducts: "Products",
    mapPortType: "Port type",
    mapTeuRankLabel: "TEU rank",
    mapTeuRank: (rank) => `#${rank} globally`,
    notamUntil: "Until",
    earthquakeTsunami: "TSUNAMI",
    earthquakeDepth: "Depth:",
    invalidDateInUrl: "Invalid date in URL.",
    couldNotLoadNewsletter: "Could not load newsletter.",
    confirmSubscriptionTitle: "Confirm subscription",
    confirmingSubscription: "Confirming your subscription…",
    invalidConfirmLink: "Invalid confirmation link.",
    subscriptionConfirmed: "Subscription confirmed!",
    youreSubscribed: "You're subscribed",
    confirmationFailed: "Confirmation failed",
    goToLiveMap: "Go to live map",
    backToLiveMap: "← Live map",
    somethingWentWrong: "Something went wrong. Please try again later.",
    unsubscribeTitle: "Unsubscribe",
    processingUnsubscribe: "Processing…",
    alreadyUnsubscribed: "Already unsubscribed",
    unsubscribed: "Unsubscribed",
    notOnMailingList: "This email is not on our mailing list.",
    removedFromList: "You've been removed from the daily briefing list. You won't receive any more emails from us.",
    invalidLink: "Invalid link",
    invalidUnsubscribeLink: "Invalid unsubscribe link.",
  },
  ar: {
    about: "حول",
    newsletter: "النشرة",
    subscribe: "اشتراك",
    filter6h: "٦س",
    filter24h: "٢٤س",
    filter7d: "٧أ",
    filter30d: "٣٠أ",
    events: "أحداث",
    loading: "جارٍ التحميل…",
    noEvents: "لا توجد أحداث.",
    showArticles: "عرض المقالات ▾",
    hideArticles: "إخفاء المقالات ▴",
    mapTab: "الخريطة",
    listTab: "الأحداث",
    briefingsTab: "النشرات",
    tabMarkets: "الأسواق",
    tabForecasts: "التوقعات",
    tabEvents: "الأحداث",
    dateFrom: "من تاريخ",
    dateTo: "إلى تاريخ",
    clearDateRange: "مسح النطاق الزمني",
    topicHistoryTitle: "مواضيع سابقة",
    topicHistoryEmpty: "لا مواضيع لهذه الفترة",
    allMonths: "كل الأشهر",
    notams: "نوتام",
    earthquakes: "زلازل",
    locations: "مواقع",
    minutesAgo: (n) => `منذ ${n} د`,
    hoursAgo: (n) => `منذ ${n} س`,
    daysAgo: (n) => `منذ ${n} ي`,
    justNow: "الآن",
    articleCount: (n, sources) => {
      if (sources && sources.length > 0) {
        const first = sources[0]
        const rest = n - 1
        return rest > 0 ? `${first} و${rest} آخرين` : first
      }
      return `${n} مقال${n !== 1 ? "ات" : ""}`
    },
    eventCount: (n) => `${n} حدث${n !== 1 ? " ًا" : ""}`,
    subscribeTitle: "النشرات اليومية",
    subscribeTagline:
      "احصل على أبرز أخبار النزاعات في بريدك الإلكتروني يومياً.",
    checkEmailConfirm: "تحقق من بريدك الإلكتروني للتأكيد.",
    subscribingLabel: "جارٍ الاشتراك…",
    markets: "الأسواق",
    symbolCol: "رمز",
    priceCol: "السعر",
    changeCol: "تغيير%",
    noDataYet: "لا بيانات بعد",
    streamKeys: {
      stock: "أسهم",
      crypto: "كريبتو",
      commodity: "سلع",
      forex: "فوركس",
      bond: "سندات",
      index: "مؤشرات",
    },
    pastBriefings: "النشرات السابقة",
    selectBriefing: "اختر نشرة من القائمة للقراءة.",
    noBriefingsYet: "لا توجد نشرات منشورة بعد.",
    back: "رجوع",
    imageCredit: "الصورة:",
    openSourceRealtime: "مفتوح المصدر · مباشر",
    aboutHeroTagline:
      "منصة استخبارات آنية تحول الأخبار الخام إلى صورة شاملة للنزاعات العالمية.",
    aboutWhatWeDoTitle: "ما نفعله",
    aboutWhatWeDo:
      `ترصد ${constants.APP_NAME} مئات المصادر الإخبارية — وكالات الأنباء وخلاصات RSS والمنافذ الإقليمية — وتستخدم معالجة اللغة الطبيعية لاستخلاص الأحداث وتصنيفها وتحديد مواقعها الجغرافية فور وقوعها. والنتيجة خريطة تفاعلية حية يمكنك من خلالها استكشاف النزاعات والاحتجاجات والكوارث والتطورات السياسية في أي مكان من العالم.`,
    aboutLegendTitle: "دليل التصنيفات",
    aboutContactTitle: "تواصل معنا",
    aboutContactFooter:
      `${constants.APP_NAME} مشروع مستقل صغير. نسعى للرد خلال ٤٨ ساعة، لكن لا نستطيع ضمان الرد على جميع الرسائل. للأمور العاجلة، يرجى كتابة «عاجل» في سطر الموضوع.`,
    contactLabelGeneral: "استفسارات عامة",
    contactLabelData: "طلبات المصادر والبيانات",
    contactLabelPress: "الإعلام والصحافة",
    contactNoteData:
      "هل تريد منا تتبع منطقة أو منفذ إعلامي أو خلاصة إخبارية معينة؟ أرسل لنا التفاصيل.",
    contactNotePress:
      "لاستخدام بياناتنا أو تضمين خرائطنا إعلامياً، يرجى التواصل معنا قبل النشر.",
    categoryDescs: {
      conflict: "اشتباكات مسلحة، عمليات عسكرية، غارات جوية",
      protest: "مظاهرات، اضطرابات مدنية، إضرابات",
      disaster: "كوارث طبيعية، حوادث صناعية",
      political: "انتخابات، دبلوماسية، قرارات حكومية",
      economic: "عقوبات، أحداث اقتصادية، اضطرابات تجارية",
      crime: "جرائم بارزة، جريمة منظمة، اعتقالات",
      general: "أحداث جديرة بالاهتمام",
    },
    privacyPageTitle: "سياسة الخصوصية",
    termsPageTitle: "شروط الخدمة",
    lastUpdated: "آخر تحديث:",
    termsLink: "شروط الخدمة",
    privacyLink: "سياسة الخصوصية",
    cookies: {
      accept: "قبول الكوكيز",
      decline: "رفض",
      message:
        "نحن نستخدم الكوكيز لتحليل حركة الموقع عبر Google Analytics. لا يتم جمع أي بيانات شخصية دون موافقتك.",
    },
    hideSidebar: "إخفاء الشريط الجانبي",
    showSidebar: "إظهار الشريط الجانبي",
    clearTimeFilter: "مسح فلتر الوقت",
    clearTopicFilter: "مسح فلتر الموضوع",
    switchToArabic: "التبديل إلى العربية",
    switchToEnglish: "التبديل إلى الإنجليزية",
    noEventsFiltered: "لا توجد أحداث تطابق الفلاتر الحالية.",
    sentBullish: "صعودي",
    sentBearish: "هبوطي",
    sentNeutral: "محايد",
    marketForecasts: "توقعات الأسواق",
    noForecasts: "لا توجد توقعات متاحة",
    forecastPlaceholderNote: "توقعات مدمجة بالأحداث — الاتجاه من الأخبار وتاريخ الأسعار.",
    forecastNote: "توقعات مدمجة بالأحداث — الاتجاه من الأخبار وتاريخ الأسعار.",
    forecastHorizon1d: "يوم واحد",
    forecastHorizon5d: "٥ أيام",
    forecastProbUp: "احتمال الصعود",
    forecastAccuracy: "الدقة",
    forecastNoModel: "لا توجد توقعات بعد — عبّئ الأسعار ودرّب النموذج.",
    forecastProjection: "الإسقاط",
    forecastHistory: "السجل",
    navMap: "الخريطة",
    navMarkets: "الأسواق",
    navDemo: "عرض",
    demoHeroTitle: "شاهد كيف يعمل",
    demoHeroTagline: "جولة سريعة حول كيفية تحويل Event Horizon لحدث إخباري إلى تفسير لحركة السوق — مباشرة، على بيانات حقيقية.",
    demoSection1Title: "١. سوق حي، مُفسَّر",
    demoSection1Body: "يظهر كل حدث إخباري موجّه كعلامة ▲▼ على خط السعر. انقر على أي نقطة في الرسم البياني لفتح \"اشرح هذه الحركة\" ورؤية الأحداث التي كانت تحركها في تلك اللحظة بالتحديد.",
    demoSection2Title: "٢. لماذا يتحرك الآن؟",
    demoSection2Body: "يجمع مقياس الضغط أدناه كل حدث تم توجيهه مؤخرًا في إشارة صافية واحدة — نفس النتيجة المرجّحة بالتضاؤل الزمني التي يستخدمها نموذج التنبؤ نفسه.",
    demoSection3Title: "٣. يصل إلى بريدك أيضًا",
    demoSection3Body: "تتضمن النشرة اليومية الآن قسم \"تحركات الأسواق بأخبار اليوم\" — أكبر المتحركين لليوم، كل منها بجملة تفسيرية واحدة.",
    demoSection4Title: "٤. تلقَّ إشعارًا لحظة حدوثه",
    demoSection4Body: "حدّد حد تنبيه الحركة لأي رمز (زر \"نبّهني\" أعلاه) واحصل على بريد إلكتروني لحظة تجاوزه — مرفقًا بالأحداث المسؤولة على الأرجح.",
    demoCtaMap: "استكشف الخريطة الحية",
    demoCtaMarkets: "افتح لوحة الأسواق الكاملة",
    demoCtaNewsletter: "اقرأ نشرة اليوم",
    eventsImpactHeatmap: "تأثير الأحداث على الأسواق",
    mostImpacted: "المؤشرات الأكثر تأثراً",
    heatmapNet: "صافي ضغط الأحداث حسب الفئة",
    heatmapEmpty: "لا توجد أحداث مرجّحة في هذه الفترة",
    heatmapUp: "ضغط صعودي",
    heatmapDown: "ضغط هبوطي",
    eventCountLabel: "أحداث",
    indicatorsCompare: "أداء المؤشرات",
    indicatorsCompareNote: "الإغلاق اليومي، معاد ضبطه إلى ٪٠ في بداية الفترة — يوضح كيف تتحرك المؤشرات مقابل بعضها.",
    causeEffectCategoriesTitle: "فئات الأحداث ← الأثر",
    causeEffectTopicsTitle: "مواضيع الأحداث ← الأثر",
    causeEffectNote: "كيف تضغط الأحداث الأخيرة على كل مؤشر سوقي. سماكة الخط = القوة، اللون = الاتجاه.",
    causeEffectEmpty: "لا توجد أحداث مرجّحة لرسمها في هذه الفترة",
    causeLabel: "الأحداث",
    effectLabel: "الآثار",
    whyMovingTitle: "لماذا يتحرك؟",
    whyMovingNet: "صافي ضغط الأخبار",
    whyMovingUp: "يدفع للأعلى",
    whyMovingDown: "يدفع للأسفل",
    whyMovingEmpty: "لا يوجد ضغط أخبار ملموس على هذا المؤشر في هذه الفترة.",
    whyMovingArticles: "مقالات",
    spikeExplainTitle: "اشرح هذه الحركة",
    spikeExplainClose: "إغلاق",
    spikeExplainHint: "انقر على نقطة في الرسم البياني لمعرفة ما الذي كان يحركها.",
    alertSubscribeButton: "نبّهني",
    alertSubscribeTitle: "تنبيه الحركة",
    alertThresholdLabel: "نبّهني عند حركة بمقدار",
    alertSubscribing: "جارٍ الاشتراك…",
    pressureTitle: "ضغط الأخبار مقابل السعر",
    pressureNote: "صافي وزن الأحداث الموجّهة إلى هذا المؤشر يوميًا (أعمدة) والمشاعر المالية (خط)، على نفس الخط الزمني لمخطط السعر أعلاه.",
    pressureEmpty: "لا توجد أحداث إخبارية موجّهة إلى هذا المؤشر في هذه الفترة.",
    pressureRangeCap: "يُعرض لآخر ٩٠ يومًا كحد أقصى.",
    pressureNet: "الوزن الصافي",
    pressureSentiment: "المشاعر",
    gaugeTitle: "ضغط الأخبار",
    gaugeQuiet: "هادئ",
    gaugeNormal: "طبيعي",
    gaugeElevated: "مرتفع",
    gaugeIntense: "شديد",
    trackRecordTitle: "سجل دقة التوقعات",
    trackRecordBaseline: "خط الأساس العشوائي",
    trackRecordRecent: "أحدث التوقعات",
    trackRecordNote: "التوقعات تقيس العلاقة بين الأخبار والأسواق — وليست نصيحة استثمارية.",
    trackRecordBrier: "درجة براير (الأقل = معايرة أفضل)",
    trackRecordScored: "مُقيَّمة",
    scatterTitle: "المشاعر مقابل العائد",
    scatterNote: "المشاعر المالية الأسبوعية للأحداث الموجّهة مقابل العائد الأسبوعي المحقق. الارتباط الضعيف هو النتيجة الصادقة المتوقعة.",
    scatterNotEnough: "لا توجد بيانات أحداث وأسعار متداخلة كافية بعد.",
    markerLegend: "▲▼ أحداث إخبارية موجّهة إلى هذا المؤشر",
    rangeLabel: "الفترة",
    range1d: "يوم",
    range1w: "أسبوع",
    range1m: "شهر",
    range3m: "٣ أشهر",
    range1y: "سنة",
    range5y: "٥ سنوات",
    watchlist: "قائمة المتابعة",
    moversTitle: "الأكثر تحركًا",
    moversGainers: "الرابحون",
    moversLosers: "الخاسرون",
    moversVolatile: "الأكثر تقلبًا",
    symbolSelectPrompt: "اختر رمزًا لعرض الرسم البياني",
    symbolRangeHigh: "أعلى",
    symbolRangeLow: "أدنى",
    symbolRangeChange: "التغيّر",
    symbolBrowser: "كل الرموز",
    symbolBrowserNote: "تصفّح كل الرموز المتتبَّعة حسب الفئة؛ انقر على رمز لعرض سجله.",
    groupTopStock: "أبرز الأسهم",
    groupTopCrypto: "أبرز العملات الرقمية",
    groupResource: "الموارد",
    groupForex: "العملات",
    groupBond: "السندات",
    groupIndex: "المؤشرات",
    groupOther: "أخرى",
    forecastInfoTitle: "كيف تعمل التوقعات",
    forecastInfoHow:
      "الأسعار اليومية التاريخية هي الهدف؛ وأحداث الأخبار المُوجَّهة والمُصنَّفة هي السمات. يتعلّم النموذج ما إذا كانت الأحداث تتنبأ فعليًا بالعائد المستقبلي بين سعرين حقيقيين.",
    forecastInfoSymbols: "الرموز الأساسية",
    forecastInfoHorizons: "الآفاق: عائد يوم واحد و٥ أيام.",
    forecastInfoRouter: "موجِّه الأحداث",
    forecastInfoAccuracy: "دقة الاتجاه المباشرة",
    priceVolume: "الحجم",
    priceNoHistory: "لا يوجد سجل أسعار",
    affectedIndicators: "المؤشرات المتأثرة",
    magnitudeBuckets: {
      strong_down: "هبوط قوي ↓",
      down: "هبوط",
      flat: "ثابت",
      up: "صعود",
      strong_up: "صعود قوي ↑",
    },
    volatilityBuckets: {
      calm: "هادئ",
      normal: "عادي",
      elevated: "مرتفع",
    },
    reliabilityLabels: {
      high: "عالية",
      med: "متوسطة",
      low: "منخفضة",
    },
    pointTypeLabels: {
      exchange: "بورصة الأسهم",
      commodity_exchange: "بورصة السلع",
      port: "ميناء رئيسي",
      central_bank: "بنك مركزي",
    },
    mapTimezone: "المنطقة الزمنية",
    mapCurrency: "العملة",
    mapWebsite: "الموقع",
    mapProducts: "المنتجات",
    mapPortType: "نوع الميناء",
    mapTeuRankLabel: "ترتيب TEU",
    mapTeuRank: (rank) => `عالمياً #${rank}`,
    notamUntil: "حتى",
    earthquakeTsunami: "تسونامي",
    earthquakeDepth: "العمق:",
    invalidDateInUrl: "تاريخ غير صحيح في الرابط.",
    couldNotLoadNewsletter: "تعذّر تحميل النشرة.",
    confirmSubscriptionTitle: "تأكيد الاشتراك",
    confirmingSubscription: "جارٍ تأكيد اشتراكك…",
    invalidConfirmLink: "رابط التأكيد غير صحيح.",
    subscriptionConfirmed: "تم تأكيد الاشتراك!",
    youreSubscribed: "أنت مشترك",
    confirmationFailed: "فشل التأكيد",
    goToLiveMap: "اذهب إلى الخريطة المباشرة",
    backToLiveMap: "الخريطة المباشرة",
    somethingWentWrong: "حدث خطأ ما. يرجى المحاولة لاحقاً.",
    unsubscribeTitle: "إلغاء الاشتراك",
    processingUnsubscribe: "جارٍ المعالجة…",
    alreadyUnsubscribed: "ألغيت اشتراكك مسبقاً",
    unsubscribed: "تم إلغاء الاشتراك",
    notOnMailingList: "هذا البريد الإلكتروني غير مشترك في قائمتنا.",
    removedFromList: "لقد تمت إزالتك من قائمة النشرات اليومية. لن تتلقى منا أي رسائل إلكترونية بعد الآن.",
    invalidLink: "رابط غير صحيح",
    invalidUnsubscribeLink: "رابط إلغاء الاشتراك غير صحيح.",
  },
}
