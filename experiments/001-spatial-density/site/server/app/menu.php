<?php
// The site menu: the only copy. Pages are stored without it and the renderer adds it to
// every HTML page per request, so changing the menu means changing this file only.
// Works on PHP 7.4 and later.

function site_menu_items()
{
    return [
        ['Map', '/'],
        ['Search', '/search/'],
        ['States', '/states/'],
        ['Changes', '/changes/'],
        ['For agents', '/for-agents/'],
        ['Access', '/access/'],
    ];
}

/** The header for the page at $path, with that page's own menu item marked. */
function site_site_header($path)
{
    $links = '';
    foreach (site_menu_items() as $item) {
        $href = htmlspecialchars($item[1], ENT_QUOTES, 'UTF-8');
        $label = htmlspecialchars($item[0], ENT_QUOTES, 'UTF-8');
        $on = $path === $item[1];
        $links .= '<a href="' . $href . '" class="nav-link ' . ($on ? 'active' : '') . '"'
            . ($on ? ' aria-current="page"' : '') . '>' . $label . '</a>';
    }
    return '<header class="site-header"> <div class="container header-inner"> '
        . '<a href="/" class="wordmark">DHK / Towers</a> <nav class="nav" aria-label="Site"> '
        . $links . ' </nav> </div> </header>';
}
