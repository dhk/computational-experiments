<?php
// Serves the site from one SQLite file per snapshot. Each row is one address: a page body
// rendered from that snapshot's data (gzip), its content type and a hash. HTML pages are
// stored without the menu; the renderer adds it from menu.php. Nothing is cached on the server.
// Works on PHP 7.4 and later, with the sqlite3 or pdo_sqlite extension.

require_once __DIR__ . '/menu.php';

const SITE_PLACEHOLDER = '<!--#site-header-->';
const SITE_SITEMAP_SIZE = 10000;

/**
 * The database: $SITE_DB if set, else the release's own db.sqlite link (each release is pinned to
 * the database it was checked against, so one switch of `current` changes code and data together),
 * else, for releases made before that, ~/fcc-wireless.dhk.io/db/current.sqlite beside releases/.
 */
function site_db_path()
{
    $env = getenv('SITE_DB');
    if ($env) {
        return $env;
    }
    // index.php sits in <base>/releases/<release>/app/..
    $release = realpath(__DIR__ . '/..');
    if (is_file($release . '/db.sqlite')) {
        return $release . '/db.sqlite';
    }
    return dirname($release, 2) . '/db/current.sqlite';
}

class SiteDb
{
    private $sqlite = null;
    private $pdo = null;

    public function __construct($path)
    {
        if (!is_file($path)) {
            throw new RuntimeException('no database');
        }
        if (class_exists('SQLite3')) {
            $this->sqlite = new SQLite3($path, SQLITE3_OPEN_READONLY);
            $this->sqlite->busyTimeout(2000);
        } else {
            $this->pdo = new PDO('sqlite:' . $path);
            $this->pdo->setAttribute(PDO::ATTR_ERRMODE, PDO::ERRMODE_EXCEPTION);
        }
    }

    /** Rows for a query with positional parameters. */
    public function rows($sql, array $params = [])
    {
        if ($this->sqlite) {
            $st = $this->sqlite->prepare($sql);
            foreach ($params as $i => $v) {
                $st->bindValue($i + 1, $v, is_int($v) ? SQLITE3_INTEGER : SQLITE3_TEXT);
            }
            $res = $st->execute();
            $out = [];
            while ($r = $res->fetchArray(SQLITE3_ASSOC)) {
                $out[] = $r;
            }
            return $out;
        }
        $st = $this->pdo->prepare($sql);
        $st->execute($params);
        return $st->fetchAll(PDO::FETCH_ASSOC);
    }

    public function page($path)
    {
        $r = $this->rows('SELECT path, type, hash, html, gz FROM pages WHERE path = ?', [$path]);
        return $r ? $r[0] : null;
    }

    public function info($key)
    {
        $r = $this->rows('SELECT value FROM info WHERE key = ?', [$key]);
        return $r ? $r[0]['value'] : null;
    }
}

function site_menu_hash()
{
    static $h = null;
    if ($h === null) {
        $h = substr(hash('sha256', site_site_header('')), 0, 12);
    }
    return $h;
}

/**
 * The response for one request, as [status, headers, body].
 * $req: uri, method, accept_encoding, if_none_match, host.
 */
function site_render(SiteDb $db, array $req)
{
    $uri = isset($req['uri']) ? $req['uri'] : '/';
    $method = strtoupper(isset($req['method']) ? $req['method'] : 'GET');
    $gzipOk = site_accepts_gzip(isset($req['accept_encoding']) ? $req['accept_encoding'] : '');
    $inm = isset($req['if_none_match']) ? $req['if_none_match'] : '';
    $base = $db->info('site_url') ?: 'https://fcc-wireless.dhk.io';

    if ($method !== 'GET' && $method !== 'HEAD') {
        return [405, ['Allow' => 'GET, HEAD', 'Content-Type' => 'text/plain; charset=utf-8'], "Method not allowed\n"];
    }
    $qpos = strpos($uri, '?');
    $query = $qpos === false ? '' : substr($uri, $qpos);
    $path = rawurldecode($qpos === false ? $uri : substr($uri, 0, $qpos));
    if ($path === '' || $path[0] !== '/' || strpos($path, "\0") !== false || preg_match('#(^|/)\.\.?(/|$)#', $path)) {
        return site_not_found($db, $method);
    }

    if ($path === '/410') {
        return site_gone($db, $method, $path);
    }
    $row = $path === '/404' ? null : $db->page($path);
    if (!$row && substr($path, -11) === '/index.html') {
        $row = $db->page(substr($path, 0, -10));
    }
    if (!$row && substr($path, -1) !== '/' && $db->page($path . '/')) {
        return [301, ['Location' => $path . '/' . $query, 'Content-Type' => 'text/plain; charset=utf-8'], "Moved to $path/\n"];
    }
    if (!$row) {
        $made = site_generated($db, $path, $base);
        if ($made) {
            return site_send($made[0], $made[1], $method, $inm, false, null);
        }
        if (site_is_gone($db, $path)) {
            return site_gone($db, $method, $path);
        }
        return site_not_found($db, $method);
    }
    // The menu marks the current page by the stored address, so /summary/index.html marks Summary too.
    return site_send($row['type'], $row, $method, $inm, $gzipOk, $row['path']);
}

/** True when Accept-Encoding allows gzip: "gzip" or "*" with a q value above 0 (RFC 9110 12.5.3). */
function site_accepts_gzip($header)
{
    $gzip = null;
    $star = null;
    foreach (explode(',', $header) as $part) {
        $bits = array_map('trim', explode(';', $part));
        $coding = strtolower(array_shift($bits));
        $q = 1.0;
        foreach ($bits as $b) {
            if (preg_match('/^q\s*=\s*([0-9.]+)$/i', $b, $m)) {
                $q = (float) $m[1];
            }
        }
        if ($coding === 'gzip' || $coding === 'x-gzip') {
            $gzip = $q;
        } elseif ($coding === '*') {
            $star = $q;
        }
    }
    if ($gzip !== null) {
        return $gzip > 0;
    }
    return $star !== null && $star > 0;
}

/** Send a stored row (or generated text when $row is a string). */
function site_send($type, $row, $method, $inm, $gzipOk, $path)
{
    $headers = ['Content-Type' => $type, 'Cache-Control' => 'public, max-age=3600', 'X-Content-Type-Options' => 'nosniff'];
    if (is_string($row)) {
        $etag = '"' . substr(hash('sha256', $row), 0, 20) . '"';
        $body = $row;
        $gzip = false;
    } else {
        $html = (int) $row['html'] === 1;
        $etag = '"' . $row['hash'] . ($html ? '-' . site_menu_hash() : '') . '"';
        if ($html) {
            $body = site_with_menu(gzdecode($row['gz']), $path);
            $gzip = false;
        } elseif ($gzipOk) {
            $body = $row['gz'];
            $gzip = true;
            // The gzip bytes are a different representation, so they get their own strong validator.
            $etag = '"' . $row['hash'] . '-gz"';
        } else {
            $body = gzdecode($row['gz']);
            $gzip = false;
        }
        $headers['Vary'] = 'Accept-Encoding';
    }
    $headers['ETag'] = $etag;
    if ($inm !== '' && in_array($etag, array_map('trim', explode(',', $inm)), true)) {
        $keep = ['ETag' => $etag, 'Cache-Control' => $headers['Cache-Control']];
        if (isset($headers['Vary'])) {
            $keep['Vary'] = $headers['Vary'];
        }
        return [304, $keep, ''];
    }
    if ($gzip) {
        $headers['Content-Encoding'] = 'gzip';
    }
    $headers['Content-Length'] = (string) strlen($body);
    return [200, $headers, $method === 'HEAD' ? '' : $body];
}

function site_with_menu($html, $path)
{
    $i = strpos($html, SITE_PLACEHOLDER);
    if ($i === false) {
        return $html;
    }
    return substr($html, 0, $i) . site_site_header($path) . substr($html, $i + strlen(SITE_PLACEHOLDER));
}

function site_not_found(SiteDb $db, $method)
{
    $row = $db->page('/404');
    $body = $row ? site_with_menu(gzdecode($row['gz']), '/404') : "Not found\n";
    $type = $row ? $row['type'] : 'text/plain; charset=utf-8';
    return [404, ['Content-Type' => $type, 'Content-Length' => (string) strlen($body)], $method === 'HEAD' ? '' : $body];
}

/**
 * True for the page, Markdown twin or data.json of a structure that had a page in an earlier
 * release and has none in this one (the pack's gone table, scripts/pack-site.py --previous-db).
 */
function site_is_gone(SiteDb $db, $path)
{
    if ($db->info('gone') !== '1' || !preg_match('#^/structures/([0-9]+)(/|/index\.html|\.md|/data\.json)?$#', $path, $m)) {
        return false;
    }
    return (bool) $db->rows('SELECT 1 FROM gone WHERE path = ?', ['/structures/' . $m[1] . '/']);
}

/** 410 Gone: the stored /410 page for HTML addresses, a line of text for twins and data.json. */
function site_gone(SiteDb $db, $method, $path)
{
    $row = preg_match('#(\.md|/data\.json)$#', $path) ? null : $db->page('/410');
    $body = $row ? site_with_menu(gzdecode($row['gz']), '/410') : "Gone: this structure had a page in an earlier snapshot and has none now.\n";
    $type = $row ? $row['type'] : 'text/plain; charset=utf-8';
    return [410, ['Content-Type' => $type, 'Content-Length' => (string) strlen($body)], $method === 'HEAD' ? '' : $body];
}

/** Crawlers named in robots.txt: search engines, and AI crawlers for training, search and user fetches. */
function site_crawlers()
{
    return ['Googlebot', 'Google-Extended', 'Bingbot', 'Applebot', 'Applebot-Extended', 'DuckDuckBot',
        'ClaudeBot', 'Claude-SearchBot', 'Claude-User', 'GPTBot', 'OAI-SearchBot', 'ChatGPT-User',
        'PerplexityBot', 'Perplexity-User', 'CCBot'];
}

/** HTML pages the release serves as plain files, not from the database (the map, at /). */
function site_plain_pages(SiteDb $db)
{
    $v = $db->info('plain_pages');
    $list = $v ? json_decode($v, true) : [];
    return is_array($list) ? array_values(array_filter($list, 'is_string')) : [];
}

/** robots.txt and the sitemaps, made from the list of HTML pages in the database. */
function site_generated(SiteDb $db, $path, $base)
{
    $xml = 'application/xml; charset=utf-8';
    if ($path === '/robots.txt') {
        if ($db->info('sample') === '1') {
            return ['text/plain; charset=utf-8', "User-agent: *\nDisallow: /\n\nSitemap: $base/sitemap.xml\n"];
        }
        // Search engines and AI crawlers are welcome to read, cite and train on the site (DHK's choice
        // for drugs.dhk.io on 2026-12-16, applied here too). Named groups make that explicit for each
        // crawler; Content-Signal states it for any crawler that reads the signal.
        $signal = "Content-Signal: search=yes, ai-input=yes, ai-train=yes\n";
        $lines = "# Data: CC BY 4.0, Dave Holmes-Kinsella, from FCC public data. Agents: start at $base/llms.txt\n\n";
        foreach (site_crawlers() as $agent) {
            $lines .= "User-agent: $agent\n";
        }
        $lines .= $signal . "Allow: /\n\nUser-agent: *\n" . $signal . "Allow: /\n\n";
        return ['text/plain; charset=utf-8', $lines . "Sitemap: $base/sitemap.xml\n"];
    }
    if ($path === '/sitemap.xml') {
        $n = (int) $db->rows("SELECT COUNT(*) AS n FROM pages WHERE html = 1 AND path NOT IN ('/404', '/410')")[0]['n'] + count(site_plain_pages($db));
        $out = '<?xml version="1.0" encoding="UTF-8"?>' . "\n" . '<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' . "\n";
        $last = htmlspecialchars((string) $db->info('snapshot_date'), ENT_XML1);
        for ($i = 1; $i <= max(1, (int) ceil($n / SITE_SITEMAP_SIZE)); $i++) {
            $out .= "<sitemap><loc>$base/sitemaps/$i.xml</loc><lastmod>$last</lastmod></sitemap>\n";
        }
        return [$xml, $out . "</sitemapindex>\n"];
    }
    if (preg_match('#^/sitemaps/([1-9][0-9]*)\.xml$#', $path, $m)) {
        // Pages served as plain files (the map) come first, then the stored pages.
        $plain = array_map(function ($p) { return ['path' => $p]; }, site_plain_pages($db));
        $offset = ((int) $m[1] - 1) * SITE_SITEMAP_SIZE;
        $rows = array_slice($plain, $offset, SITE_SITEMAP_SIZE);
        $need = SITE_SITEMAP_SIZE - count($rows);
        if ($need > 0) {
            $rows = array_merge($rows, $db->rows(
                "SELECT path FROM pages WHERE html = 1 AND path NOT IN ('/404', '/410') ORDER BY path LIMIT ? OFFSET ?",
                [$need, max(0, $offset - count($plain))]
            ));
        }
        if (!$rows) {
            return null;
        }
        $out = '<?xml version="1.0" encoding="UTF-8"?>' . "\n" . '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' . "\n";
        foreach ($rows as $r) {
            $out .= '<url><loc>' . htmlspecialchars($base . $r['path'], ENT_XML1) . "</loc></url>\n";
        }
        return [$xml, $out . "</urlset>\n"];
    }
    return null;
}
