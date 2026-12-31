---
layout: page
title: News and Posts
menu: main
permalink: /blog/
---

<!--
  Post listing. The posts are written in Quarto under _blog/posts/ and
  rendered with `pixi run blog`, which also regenerates _data/blog_posts.json
  (the list looped over below). See _blog/_quarto.yml.
-->

<style>
  .blog-post { overflow: hidden; margin: 0 0 2.5em 0; }
  .blog-post h2 { margin-top: 0; margin-bottom: 0.2em; }
  .blog-post h2 a { border-bottom: none; }
  .blog-post .image.right { max-width: 25%; }
  .blog-post .image.right img { width: 100%; }
  .blog-post .blog-meta { color: #888888; font-size: 0.85em; margin-bottom: 0.75em; }
  .blog-post .blog-category {
    display: inline-block; border: solid 1px #c9c9c9; border-radius: 4px;
    padding: 0 0.5em; margin-right: 0.25em; font-size: 0.85em;
  }
</style>

<div class="blog-list">
{% for post in site.data.blog_posts %}
<article class="blog-post">
{% if post.image %}<a href="{{ post.url | relative_url }}" class="image right" style="border-bottom: none;"><img src="{{ post.image | relative_url }}" alt="" /></a>{% endif %}
<h2><a href="{{ post.url | relative_url }}">{{ post.title | escape }}</a></h2>
<p class="blog-meta">{% if post.date != "" %}{{ post.date | date: "%B %-d, %Y" }}{% endif %}{% if post.author != "" %} &middot; {{ post.author | escape }}{% endif %}{% if post.categories.size > 0 %} &middot; {% for category in post.categories %}<span class="blog-category">{{ category | escape }}</span>{% endfor %}{% endif %}</p>
<p>{{ post.description | escape }}{% if post.more %} <a href="{{ post.url | relative_url }}">Read more&nbsp;&rarr;</a>{% endif %}</p>
</article>
{% else %}
<p>No posts yet.</p>
{% endfor %}
</div>
