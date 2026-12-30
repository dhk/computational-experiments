<?php
// Renders addresses without a web server and prints one line each:
//   <status> <sha256 of the body> <path>
// For HTML the menu is put back to its placeholder before hashing, so the hash equals the
// built file's; a page without exactly one menu gets the status "nomenu".
// Used by the deploy's trial check on the server and by the tests. Command line only.
//   php app/check.php --db /abs/fcc-wireless.sqlite [--gzip | --accept-encoding 'gzip;q=0'] < paths.txt
//   php app/check.php --db /abs/fcc-wireless.sqlite --list      (every stored address)
//   php app/check.php --db /abs/fcc-wireless.sqlite --show /path (the body itself)
if (PHP_SAPI !== 'cli') {
    http_response_code(404);
    exit;
}
require_once __DIR__ . '/renderer.php';

$args = array_slice($argv, 1);
$dbPath = site_db_path();
$show = null;
$list = false;
$req = ['method' => 'GET', 'accept_encoding' => '', 'if_none_match' => ''];
for ($i = 0; $i < count($args); $i++) {
    if ($args[$i] === '--db') {
        $dbPath = $args[++$i];
    } elseif ($args[$i] === '--show') {
        $show = $args[++$i];
    } elseif ($args[$i] === '--list') {
        $list = true;
    } elseif ($args[$i] === '--method') {
        $req['method'] = $args[++$i];
    } elseif ($args[$i] === '--gzip') {
        $req['accept_encoding'] = 'gzip';
    } elseif ($args[$i] === '--accept-encoding') {
        $req['accept_encoding'] = $args[++$i];
    } elseif ($args[$i] === '--if-none-match') {
        $req['if_none_match'] = $args[++$i];
    } else {
        fwrite(STDERR, "unknown argument: {$args[$i]}\n");
        exit(2);
    }
}
$db = new SiteDb($dbPath);
if ($list) {
    foreach ($db->rows('SELECT path FROM pages ORDER BY path') as $r) {
        echo $r['path'], "\n";
    }
    exit(0);
}
if ($show !== null) {
    list($status, $headers, $body) = site_render($db, ['uri' => $show] + $req);
    fwrite(STDERR, "$status\n");
    foreach ($headers as $k => $v) {
        fwrite(STDERR, "$k: $v\n");
    }
    echo $body;
    exit(0);
}
while (($line = fgets(STDIN)) !== false) {
    $p = trim($line);
    if ($p === '') {
        continue;
    }
    list($status, $headers, $body) = site_render($db, ['uri' => $p] + $req);
    if (isset($headers['Content-Type']) && strpos($headers['Content-Type'], 'text/html') === 0 && $req['method'] !== 'HEAD') {
        $path = rawurldecode(explode('?', $p, 2)[0]);
        $header = site_site_header($path === '/404' ? '/404' : $path);
        if (strpos($body, SITE_PLACEHOLDER) !== false || substr_count($body, $header) !== 1) {
            $status = 'nomenu';
        }
        $body = str_replace($header, SITE_PLACEHOLDER, $body);
    }
    echo $status, ' ', hash('sha256', $body), ' ', $p, "\n";
}
