<?php
// Front controller for fcc-wireless.dhk.io. Every address that is not a file in this folder comes
// here (see .htaccess) and is rendered from the snapshot database; see app/renderer.php.
// With PHP's own server for a local trial: SITE_DB=/abs/fcc-wireless.sqlite php -S 127.0.0.1:8099 index.php
if (PHP_SAPI === 'cli-server') {
    $f = __DIR__ . parse_url($_SERVER['REQUEST_URI'], PHP_URL_PATH);
    if (substr($f, -1) === '/' && rtrim($f, '/') === __DIR__ && is_file(__DIR__ . '/index.html')) {
        header('Content-Type: text/html; charset=utf-8');  // the map, the home page (see .htaccess)
        readfile(__DIR__ . '/index.html');
        return true;
    }
    if (is_file($f) && strpos(realpath($f), __DIR__ . '/app/') !== 0 && basename($f) !== 'index.php') {
        return false;
    }
}
require_once __DIR__ . '/app/renderer.php';

try {
    $db = new SiteDb(site_db_path());
    list($status, $headers, $body) = site_render($db, [
        'uri' => isset($_SERVER['REQUEST_URI']) ? $_SERVER['REQUEST_URI'] : '/',
        'method' => isset($_SERVER['REQUEST_METHOD']) ? $_SERVER['REQUEST_METHOD'] : 'GET',
        'accept_encoding' => isset($_SERVER['HTTP_ACCEPT_ENCODING']) ? $_SERVER['HTTP_ACCEPT_ENCODING'] : '',
        'if_none_match' => isset($_SERVER['HTTP_IF_NONE_MATCH']) ? $_SERVER['HTTP_IF_NONE_MATCH'] : '',
    ]);
} catch (Throwable $e) {
    error_log('fcc-wireless renderer: ' . $e->getMessage());
    list($status, $headers, $body) = [503, ['Content-Type' => 'text/plain; charset=utf-8', 'Retry-After' => '60'], "The site is being updated. Try again in a minute.\n"];
}
http_response_code($status);
foreach ($headers as $k => $v) {
    header("$k: $v");
}
echo $body;
