"""Yangilik olinadigan saytlar ro'yxati.

Har bir sayt uchun robotga quyidagilarni aytamiz:
  list_url       - yangiliklar ro'yxati turgan sahifa
  list_selector  - sahifaning qaysi qismida yangiliklar turadi (CSS selektor, bo'sh bo'lsa butun sahifa)
  link_regex     - maqola havolasi qanday ko'rinishda bo'ladi; (\\d+) qismi maqolaning raqami (ID)
  body_selector  - maqola sahifasida asosiy matn turgan blok
"""

SOURCES = [
    {
        "key": "britball",
        "name": "Britball.net",
        "list_url": "https://britball.net/",
        "list_selector": "",
        "link_regex": r"/news/[^/]+/\d{4}-\d\d-\d\d-(\d+)$",
        "body_selector": "div.bb-full-text",
    },
    {
        "key": "sportsru",
        "name": "Sports.ru",
        "list_url": "https://www.sports.ru/football/tournament/premier-league/news/",
        "list_selector": "div.news-list",
        "link_regex": r"/football/(\d{6,})-[^/]+\.html$",
        "body_selector": "div.news-content__structured-body-wrapper",
    },
    {
        "key": "championat",
        "name": "Championat.com",
        "list_url": "https://www.championat.com/news/football/_england/1.html",
        "list_selector": "div.news._all",
        "link_regex": r"/football/news-(\d+)-[^/]+\.html$",
        "body_selector": "div.article-content",
    },
    # Sport-Express (https://www.sport-express.ru/football/england/) hozircha o'chirilgan:
    # sayt DDoS-Guard himoyasi ortida va oddiy robotlarni ichkariga kiritmaydi.
]
