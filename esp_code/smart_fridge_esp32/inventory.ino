// ================= FRIDGE CONTENTS + PENDING PHOTOS (from Supabase food_inventory_logs) =================
// Same rules as the app (supabase_food_repository.dart):
//  * Fridge contents: replay the confirmed rows (input adds, output removes). Raw camera photos
//    "input_..."/"output_..." are pending requests and do not count until they are confirmed.
//  * Pending: raw camera photos that no confirmation row ("app_in_..."/"app_out_...") points to
//    (by source_request_id, source_filename, or "(input_....jpg)" in the notes).
// One download gives both. Writing (saving a confirmation) is in review.ino.

#define MAX_FOOD 16
#define MAX_PENDING 40
// 0 = show all food in the fridge (any app account). 1 = only the fridge owner's food (SECRET_FRIDGE_OWNER_UID).
#define FOOD_ONLY_OWNER 0
struct FoodEntry {
  char    name[32];       // ASCII copy for the screen (fonts are ASCII only)
  char    raw[56];        // exact name as stored (used when saving a take-out, so it matches the app)
  char    key[56];        // lower-case raw name, used to merge rows
  float   qty;
  int32_t expDay;         // days since 1970 (local date), or INT32_MIN if unknown
  int32_t lastDay;        // day of the last log row (expiry fallback: +7 days, like the app)
  int32_t firstDay;       // day it was first added
};
FoodEntry foodList[MAX_FOOD];
int       foodCount = 0;          // items in the fridge, sorted soonest expiry first
bool      foodLoaded = false;     // at least one successful download
uint32_t  lastFoodFetch = 0;
bool      foodFetchPending = true;
const uint32_t FOOD_REFRESH_MS = 10UL * 60UL * 1000UL;  // full download at least this often
const uint32_t FOOD_CHECK_MS   = 20UL * 1000UL;         // small "anything new?" check (newest row id)
const uint32_t FOOD_RETRY_MS   = 20UL * 1000UL;         // after a failed download
uint32_t  lastFoodCheck = 0;
int32_t   newestRowId = -1;       // newest row id seen in the last full download

struct PendingReq {
  int32_t id;
  bool    isInput;
  bool    hasFood;
  char    name[28];       // AI guess (ASCII)
  int32_t day;            // local day it was taken
  int16_t minute;         // local minute of the day
};
PendingReq pendList[MAX_PENDING];   // newest first
int        pendCount = 0;           // entries in pendList
int        pendTotal = 0;           // all pending (can be more than MAX_PENDING)

static int32_t daysFromCivil(int y, unsigned m, unsigned d) {   // Howard Hinnant's algorithm
  y -= m <= 2;
  const int era = (y >= 0 ? y : y - 399) / 400;
  const unsigned yoe = (unsigned)(y - era * 400);
  const unsigned doy = (153 * (m + (m > 2 ? -3 : 9)) + 2) / 5 + d - 1;
  const unsigned doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
  return era * 146097 + (int32_t)doe - 719468;
}

// "2026-12-07", "2026-12-07T05:47:38.123", "...Z" or "...+00:00" -> local (Bangladesh, UTC+6) day number.
// minuteOut (optional) gets the local minute of the day.
static int32_t parseLocalDayMin(const char* s, int* minuteOut) {
  int y, mo, d, h = 0, mi = 0;
  if (!s || sscanf(s, "%4d-%2d-%2d", &y, &mo, &d) != 3) return INT32_MIN;
  int32_t day = daysFromCivil(y, mo, d);
  if (strlen(s) >= 16 && s[10] == 'T') sscanf(s + 11, "%2d:%2d", &h, &mi);
  int localMin = h * 60 + mi;
  const char* tz = strlen(s) > 19 ? strpbrk(s + 19, "Z+-") : nullptr;
  if (tz) {   // time is UTC (or has an offset): move to local time first
    int offMin = 0;
    if (*tz != 'Z') { int oh = 0, om = 0; sscanf(tz + 1, "%2d:%2d", &oh, &om); offMin = (oh * 60 + om) * (*tz == '-' ? -1 : 1); }
    localMin = h * 60 + mi - offMin + 6 * 60;
    day += (localMin >= 0) ? localMin / 1440 : -((1439 - localMin) / 1440);
    localMin = ((localMin % 1440) + 1440) % 1440;
  }
  if (minuteOut) *minuteOut = localMin;
  return day;
}
static int32_t parseLocalDay(const char* s) { return parseLocalDayMin(s, nullptr); }

int32_t todayLocalDay() {
  struct tm t;
  if (!getLocalTime(&t, 0)) return INT32_MIN;
  return daysFromCivil(t.tm_year + 1900, t.tm_mon + 1, t.tm_mday);
}

// days left until expiry: <0 expired, 0 today, 1 tomorrow ...
int foodDaysLeft(int i) {
  int32_t today = todayLocalDay();
  if (today == INT32_MIN) return 99;
  return (int)(foodList[i].expDay - today);
}

void copyAscii(char* dst, size_t n, const char* src) {   // the screen fonts are ASCII only
  size_t j = 0;
  for (size_t i = 0; src[i] && j < n - 1; i++) {
    unsigned char c = (unsigned char)src[i];
    if (c >= 0x20 && c < 0x7F) dst[j++] = (char)c;
  }
  while (j > 0 && dst[j - 1] == ' ') j--;
  dst[j] = 0;
}

static void lowerCopy(char* dst, size_t n, const char* src) {
  size_t i = 0;
  for (; src[i] && i < n - 1; i++) dst[i] = tolower((unsigned char)src[i]);
  dst[i] = 0;
}

// ---------- small Supabase REST helpers (also used by review.ino) ----------
// GET /rest/v1/<pathAndQuery>, JSON parsed into doc (with filter). Returns the HTTP code (or -1).
int supabaseGetJson(const char* pathAndQuery, JsonDocument& doc, JsonDocument& filter) {
  if (WiFi.status() != WL_CONNECTED) return -1;
  String url = String(SUPABASE_URL) + "/rest/v1/" + pathAndQuery;
  WiFiClientSecure client;
  client.setInsecure();
  client.setHandshakeTimeout(5);
  HTTPClient http;
  http.setConnectTimeout(4000);
  http.setTimeout(6000);
  if (!http.begin(client, url)) return -1;
  http.addHeader("apikey", SUPABASE_KEY);
  http.addHeader("Authorization", String("Bearer ") + SUPABASE_KEY);
  esp_task_wdt_reset();
  int code = http.GET();
  if (code == 200) {
    String body = http.getString();   // read it all first (streaming parse timed out on slow TLS reads)
    DeserializationError err = deserializeJson(doc, body, DeserializationOption::Filter(filter));
    if (!err) Serial.printf("[SUPABASE] %u bytes\n", body.length());
    if (err) { Serial.printf("[SUPABASE] bad JSON: %s\n", err.c_str()); code = -2; }
  }
  http.end();
  esp_task_wdt_reset();
  return code;
}

// POST one row into food_inventory_logs. Returns the HTTP code (201 = saved).
int supabaseInsertLog(const String& body) {
  if (WiFi.status() != WL_CONNECTED) return -1;
  String url = String(SUPABASE_URL) + "/rest/v1/food_inventory_logs";
  WiFiClientSecure client;
  client.setInsecure();
  client.setHandshakeTimeout(5);
  HTTPClient http;
  http.setConnectTimeout(4000);
  http.setTimeout(8000);
  if (!http.begin(client, url)) return -1;
  http.addHeader("apikey", SUPABASE_KEY);
  http.addHeader("Authorization", String("Bearer ") + SUPABASE_KEY);
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Prefer", "return=minimal");
  esp_task_wdt_reset();
  int code = http.POST(body);
  if (code != 201 && code != 200) Serial.printf("[SUPABASE] insert failed: HTTP %d %s\n", code, http.getString().c_str());
  http.end();
  esp_task_wdt_reset();
  return code;
}

static bool startsWith(const char* s, const char* p) { return strncmp(s, p, strlen(p)) == 0; }

bool fetchFridgeContents() {
  if (WiFi.status() != WL_CONNECTED || todayLocalDay() == INT32_MIN) return false;
  JsonDocument filter;
  filter[0]["id"] = true;
  filter[0]["filename"] = true;
  filter[0]["action_type"] = true;
  filter[0]["item_count"] = true;
  filter[0]["has_food"] = true;
  filter[0]["created_at"] = true;
  filter[0]["notes"] = true;
  JsonObject fi = filter[0]["detected_items"].add<JsonObject>();
  fi["name"] = true;
  fi["expiry_date"] = true;
  fi["user_id"] = true;
  fi["source_request_id"] = true;
  fi["source_filename"] = true;
  JsonDocument doc;
  int code = supabaseGetJson("food_inventory_logs?select=id,filename,action_type,item_count,has_food,created_at,notes,detected_items"
                             "&order=created_at.asc", doc, filter);
  if (code != 200) {
    Serial.printf("[FOOD] download failed: HTTP %d\n", code);
    return false;
  }
  JsonArray rows = doc.as<JsonArray>();
  int32_t maxId = -1;
  for (JsonObject row : rows) { int32_t id = row["id"] | 0; if (id > maxId) maxId = id; }

  // 1) references to photos that were already confirmed
  std::vector<String> refs;
  for (JsonObject row : rows) {
    const char* fn = row["filename"] | "";
    if (!startsWith(fn, "app_in_") && !startsWith(fn, "app_out_")) continue;
    for (JsonObject it : row["detected_items"].as<JsonArray>()) {
      if (!it["source_request_id"].isNull()) refs.push_back(it["source_request_id"].as<String>());
      const char* sf = it["source_filename"] | "";
      if (sf[0]) refs.push_back(sf);
    }
    const char* notes = row["notes"] | "";
    const char* p = strstr(notes, "(input_");
    if (!p) p = strstr(notes, "(output_");
    if (p) { const char* e = strchr(p, ')'); if (e) refs.push_back(String(p + 1).substring(0, e - p - 1)); }
  }
  auto isRef = [&](const String& s) { for (const String& r : refs) if (r == s) return true; return false; };

  // 2) fridge contents (confirmed rows) and pending photos (raw rows not referenced)
  static FoodEntry list[MAX_FOOD];     // static: too big for the loop task stack
  int n = 0;
  static PendingReq pend[MAX_PENDING];
  int pn = 0, ptotal = 0;
  for (JsonObject row : rows) {
    const char* fn = row["filename"] | "";
    bool raw = startsWith(fn, "input_") || startsWith(fn, "output_");
    if (raw) {
      String id = row["id"].as<String>();
      if (isRef(id) || isRef(String(fn))) continue;
      bool rowFood = row["has_food"] | true;
      if (!rowFood && startsWith(fn, "input_")) continue;   // "put in" photo with no food: hidden on the fridge screen
      ptotal++;
      if (pn >= MAX_PENDING) {   // rows come oldest first: drop the oldest, keep the newest MAX_PENDING
        memmove(&pend[0], &pend[1], sizeof(PendingReq) * (MAX_PENDING - 1));
        pn--;
      }
      PendingReq& slot = pend[pn++];
      slot.id = row["id"] | 0;
      const char* act = row["action_type"] | "input";
      slot.isInput = strcmp(act, "input") == 0 || startsWith(fn, "input_");
      slot.hasFood = row["has_food"] | true;
      JsonArray items = row["detected_items"].as<JsonArray>();
      const char* aiName = items.size() > 0 ? (items[0]["name"] | "") : "";
      copyAscii(slot.name, sizeof(slot.name), aiName);
      int mins = 0;
      slot.day = parseLocalDayMin(row["created_at"] | "", &mins);
      slot.minute = mins;
      continue;
    }
    bool hasFood = row["has_food"] | true;
    if (!hasFood) continue;
    const char* action = row["action_type"] | "input";
    float count = row["item_count"] | 1.0f;
    float delta = strcmp(action, "input") == 0 ? count : -count;
    int32_t rowDay = parseLocalDay(row["created_at"] | "");
    for (JsonObject it : row["detected_items"].as<JsonArray>()) {
      const char* uid = it["user_id"] | "";
#if FOOD_ONLY_OWNER && defined(SECRET_FRIDGE_OWNER_UID)
      if (uid[0] && strcmp(uid, SECRET_FRIDGE_OWNER_UID) != 0) continue;   // someone else's food
#endif
      (void)uid;
      const char* rawName = it["name"] | "";
      char trimmed[56];
      strncpy(trimmed, rawName, sizeof(trimmed) - 1); trimmed[sizeof(trimmed) - 1] = 0;
      { int k = strlen(trimmed); while (k > 0 && trimmed[k - 1] == ' ') trimmed[--k] = 0; }
      const char* t0 = trimmed; while (*t0 == ' ') t0++;
      if (!*t0) continue;
      char key[56];
      lowerCopy(key, sizeof(key), t0);
      int32_t exp = parseLocalDay(it["expiry_date"] | (const char*)nullptr);
      int idx = -1;
      for (int k = 0; k < n; k++) if (strcmp(list[k].key, key) == 0) { idx = k; break; }
      if (idx < 0) {
        if (n >= MAX_FOOD) continue;
        idx = n++;
        strcpy(list[idx].raw, t0); strcpy(list[idx].key, key);
        copyAscii(list[idx].name, sizeof(list[idx].name), t0);
        if (!list[idx].name[0]) strcpy(list[idx].name, "FOOD");
        list[idx].qty = 0; list[idx].expDay = INT32_MIN; list[idx].firstDay = rowDay;
      }
      list[idx].qty += delta;
      list[idx].lastDay = rowDay;
      if (exp != INT32_MIN) list[idx].expDay = exp;
    }
  }
  // keep what is still in the fridge, then sort by expiry (soonest first)
  foodCount = 0;
  for (int k = 0; k < n; k++) {
    if (list[k].qty <= 0) continue;
    if (list[k].expDay == INT32_MIN) list[k].expDay = list[k].lastDay + 7;
    foodList[foodCount++] = list[k];
  }
  for (int a = 1; a < foodCount; a++)
    for (int b = a; b > 0 && foodList[b].expDay < foodList[b - 1].expDay; b--) {
      FoodEntry t = foodList[b]; foodList[b] = foodList[b - 1]; foodList[b - 1] = t;
    }
  // pending: newest first
  pendCount = pn;
  for (int k = 0; k < pn; k++) pendList[k] = pend[pn - 1 - k];
  pendTotal = ptotal;
  foodLoaded = true;
  newestRowId = maxId;
  Serial.printf("[FOOD] %d item(s) in the fridge, %d photo(s) to confirm", foodCount, pendTotal);
  for (int k = 0; k < foodCount && k < 4; k++) Serial.printf(" | %s (%d d)", foodList[k].name, foodDaysLeft(k));
  Serial.println();
  return true;
}

// Same groups as the app dashboard: expired (< 0 days), expiring (0..3 days)
int countExpired()  { int n = 0; for (int i = 0; i < foodCount; i++) if (foodDaysLeft(i) < 0) n++; return n; }
int countExpiring() { int n = 0; for (int i = 0; i < foodCount; i++) { int d = foodDaysLeft(i); if (d >= 0 && d <= 3) n++; } return n; }

// Newest row id in the table (tiny request, a few hundred bytes). -1 on error.
static int32_t fetchNewestRowId() {
  JsonDocument filter; filter[0]["id"] = true;
  JsonDocument doc;
  int code = supabaseGetJson("food_inventory_logs?select=id&order=id.desc&limit=1", doc, filter);
  if (code != 200) return -1;
  return doc.as<JsonArray>().size() ? (int32_t)(doc[0]["id"] | 0) : 0;
}

// called from loop(): only on the home screen (or lists), so buttons stay quick elsewhere.
// Every 20 s it asks "what is the newest row?"; the full download only runs when something changed
// (new photo, saved / discarded / taken out in the app or here), or every 10 min.
void updateFridgeContents(uint32_t now) {
  if (isCapturing || currentState != STATE_IDLE_FRIDGE || reviewBusy()) return;
  if (WiFi.status() != WL_CONNECTED || todayLocalDay() == INT32_MIN) return;   // wait for Wi-Fi + clock
  bool due = foodFetchPending || now - lastFoodFetch >= FOOD_REFRESH_MS;
  if (!due) {
    if (now - lastFoodCheck < FOOD_CHECK_MS) return;
    lastFoodCheck = now;
    int32_t newest = fetchNewestRowId();
    if (newest < 0 || newest == newestRowId) return;
    Serial.printf("[FOOD] new data (row %ld), downloading\n", (long)newest);
  }
  foodFetchPending = false;
  lastFoodCheck = now;
  if (fetchFridgeContents()) { lastFoodFetch = now; uiFoodUpdated(); }
  else lastFoodFetch = now - FOOD_REFRESH_MS + FOOD_RETRY_MS;   // failed: try the full download again in 20 s
}

// after a photo is sent / saved: check again soon
void requestFridgeRefreshSoon() {
  foodFetchPending = true;
}
