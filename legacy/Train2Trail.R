# =============================================================================
# train2trail
#
# Given a GPX route, find nearby GB railway stations and enumerate runnable
# sections of the route between pairs of stations.
#
# Pipeline:
#   read_route()      read GPX, project, compute chainage along the route
#   load_stations()   fetch (and cache) the national station list
#   snap_stations()   attach chainage + access distance to each station
#   build_segments()  enumerate station-to-station sections at a target length
#
# Station data: https://github.com/davwheat/uk-railway-stations  (ODbL)
#   ~2,600 stations, derived from Trainline EU. Attribution required.
#
# Dependencies: sf, dplyr
# =============================================================================

library(sf)
library(dplyr)


# ---------------------------------------------------------------------------
# 1. ROUTE INGESTION
# ---------------------------------------------------------------------------

#' Pick a metric CRS from a lon/lat centroid.
#' EPSG:27700 (British National Grid) inside GB, otherwise the local UTM zone.
auto_crs <- function(lon, lat) {
  if (lon > -8 && lon < 2 && lat > 49.5 && lat < 61) return(27700)
  zone <- floor((lon + 180) / 6) + 1
  if (lat >= 0) 32600 + zone else 32700 + zone
}


#' Read a GPX track and compute chainage (cumulative distance along the route)
#'
#' Chainage is ALWAYS computed at full resolution, before any thinning, so
#' that route length is not underestimated by chording across bends.
#'
#' @param gpx_path   path to a .gpx file
#' @param crs_metric optional EPSG code; chosen automatically if NULL
#' @param thin_m     optional: after computing chainage, keep roughly one
#'                   point every thin_m metres. Only useful for very large
#'                   tracks; leave NULL unless you have >100k points.
#' @return sf POINT object with columns ele, chainage_m
read_route <- function(gpx_path, crs_metric = NULL, thin_m = NULL) {
  
  pts <- sf::st_read(gpx_path, layer = "track_points", quiet = TRUE)
  if (nrow(pts) < 2) stop("GPX contains fewer than two track points.")
  
  if (!"ele" %in% names(pts)) pts$ele <- NA_real_
  pts <- pts[, "ele"]
  
  if (is.null(crs_metric)) {
    cen <- sf::st_coordinates(sf::st_centroid(sf::st_union(pts)))
    crs_metric <- auto_crs(cen[1], cen[2])
  }
  pts <- sf::st_transform(pts, crs_metric)
  
  # chainage at full resolution
  xy   <- sf::st_coordinates(pts)
  step <- c(0, sqrt(diff(xy[, 1])^2 + diff(xy[, 2])^2))
  pts$chainage_m <- cumsum(step)
  
  # sanity check: flag suspicious jumps (gaps, teleports, bad points)
  big <- which(step > 500)
  if (length(big)) {
    warning(length(big), " step(s) longer than 500 m detected (largest ",
            round(max(step)), " m). Check the track for gaps before ",
            "trusting distances.")
  }
  
  # optional thinning AFTER chainage is fixed
  if (!is.null(thin_m)) {
    keep <- !duplicated(floor(pts$chainage_m / thin_m))
    keep[nrow(pts)] <- TRUE
    pts <- pts[keep, ]
  }
  
  message("Route: ", round(max(pts$chainage_m) / 1000, 1), " km, ",
          nrow(pts), " points, CRS EPSG:", crs_metric)
  pts
}


# ---------------------------------------------------------------------------
# 2. STATION LIST
# ---------------------------------------------------------------------------

STATION_URL <- paste0("https://raw.githubusercontent.com/davwheat/",
                      "uk-railway-stations/main/stations.csv")

#' Load the national GB station list, cached locally on first use
#'
#' @param route_pts optional: if supplied, stations are pre-filtered to the
#'                  route bounding box expanded by buffer_m
#' @param buffer_m  bounding-box expansion used for that pre-filter
#' @param cache     local file used to cache the download
#' @param countries restrict to constituent countries, e.g. c("england")
#' @return sf POINT object with columns name, crs_code, country
load_stations <- function(route_pts = NULL, buffer_m = 10000,
                          cache = "gb_stations.csv",
                          countries = NULL) {
  
  if (!file.exists(cache)) {
    message("Downloading station list ...")
    utils::download.file(STATION_URL, cache, quiet = TRUE)
  }
  
  df <- utils::read.csv(cache, stringsAsFactors = FALSE)
  # expected columns: stationName, lat, long, crsCode, constituentCountry
  
  df <- df[!is.na(df$lat) & !is.na(df$long), ]
  if (!is.null(countries)) {
    df <- df[tolower(df$constituentCountry) %in% tolower(countries), ]
  }
  
  st <- sf::st_as_sf(df, coords = c("long", "lat"), crs = 4326)
  st <- st[, c("stationName", "crsCode", "constituentCountry")]
  names(st)[1:3] <- c("name", "crs_code", "country")
  
  if (!is.null(route_pts)) {
    st <- sf::st_transform(st, sf::st_crs(route_pts))
    bb <- sf::st_bbox(route_pts)
    bb[c("xmin", "ymin")] <- bb[c("xmin", "ymin")] - buffer_m
    bb[c("xmax", "ymax")] <- bb[c("xmax", "ymax")] + buffer_m
    st <- st[sf::st_intersects(st, sf::st_as_sfc(bb), sparse = FALSE)[, 1], ]
  }
  
  message("Stations available: ", nrow(st))
  st
}


# ---------------------------------------------------------------------------
# 3. SNAPPING
# ---------------------------------------------------------------------------

#' Attach chainage and access distance to each station
#'
#' @param max_access_m  discard stations further than this from the route
#' @param detour_factor multiplier on the straight-line access distance, to
#'        crudely allow for the fact that you cannot walk in a straight line
#'        from the platform to the trail. Set to 1 for raw distance.
#' @return sf POINT object, sorted by chainage, with access_m and chainage_m
snap_stations <- function(stations, route_pts,
                          max_access_m = 5000,
                          detour_factor = 1.3) {
  
  if (sf::st_crs(stations) != sf::st_crs(route_pts)) {
    stations <- sf::st_transform(stations, sf::st_crs(route_pts))
  }
  
  idx <- sf::st_nearest_feature(stations, route_pts)
  d   <- as.numeric(sf::st_distance(stations, route_pts[idx, ],
                                    by_element = TRUE))
  
  stations$chainage_m   <- route_pts$chainage_m[idx]
  stations$access_raw_m <- d
  stations$access_m     <- d * detour_factor
  
  out <- stations |>
    dplyr::filter(access_m <= max_access_m) |>
    dplyr::arrange(chainage_m)
  
  message("Stations within ", max_access_m, " m of the route: ", nrow(out))
  out
}


# ---------------------------------------------------------------------------
# 4. SEGMENT ENUMERATION
# ---------------------------------------------------------------------------

#' Ascent and descent between two chainages, using a hysteresis threshold so
#' that GPS elevation noise does not inflate the totals.
segment_relief <- function(route_pts, c_start, c_end, threshold_m = 5) {
  
  seg <- route_pts[route_pts$chainage_m >= c_start &
                     route_pts$chainage_m <= c_end, ]
  ele <- seg$ele[!is.na(seg$ele)]
  if (length(ele) < 2) return(c(ascent_m = NA_real_, descent_m = NA_real_))
  
  ref <- ele[1]; up <- 0; down <- 0
  for (e in ele[-1]) {
    d <- e - ref
    if (d >=  threshold_m) { up   <- up   + d; ref <- e }
    if (d <= -threshold_m) { down <- down - d; ref <- e }
  }
  c(ascent_m = up, descent_m = down)
}


#' Naismith-style running time estimate, in hours
estimate_time <- function(dist_km, ascent_m,
                          flat_pace_min_km = 7,
                          min_per_100m_gain = 6) {
  asc <- ifelse(is.na(ascent_m), 0, ascent_m)
  (dist_km * flat_pace_min_km + (asc / 100) * min_per_100m_gain) / 60
}


#' Enumerate all station-to-station sections matching a target distance
#'
#' @param target_km      desired section length
#' @param tol_km         acceptable deviation from the target
#' @param include_access count the two station-to-trail legs in the total
#' @param min_gap_km     ignore station pairs closer than this along the route
#'                       (removes near-duplicate options)
#' @return data.frame of candidate sections, closest match to target first
build_segments <- function(stations, route_pts,
                           target_km = 40, tol_km = 5,
                           include_access = TRUE,
                           min_gap_km = 1,
                           flat_pace_min_km = 7,
                           relief_threshold_m = 5) {
  
  n <- nrow(stations)
  if (n < 2) stop("Need at least two stations within the access threshold.")
  
  ch  <- stations$chainage_m
  acc <- stations$access_m
  nm  <- stations$name
  cr  <- stations$crs_code
  
  pairs <- expand.grid(i = seq_len(n), j = seq_len(n))
  pairs <- pairs[pairs$i < pairs$j, ]
  
  run_km    <- (ch[pairs$j] - ch[pairs$i]) / 1000
  access_km <- (acc[pairs$i] + acc[pairs$j]) / 1000
  total_km  <- if (include_access) run_km + access_km else run_km
  
  ok <- run_km >= min_gap_km & abs(total_km - target_km) <= tol_km
  pairs     <- pairs[ok, ]
  run_km    <- run_km[ok]
  access_km <- access_km[ok]
  total_km  <- total_km[ok]
  
  if (!nrow(pairs)) {
    warning("No sections matched. Try a larger tol_km or max_access_m.")
    return(data.frame())
  }
  
  rel <- t(vapply(seq_len(nrow(pairs)), function(k) {
    segment_relief(route_pts, ch[pairs$i[k]], ch[pairs$j[k]],
                   relief_threshold_m)
  }, numeric(2)))
  
  out <- data.frame(
    start_station    = nm[pairs$i],
    start_crs        = cr[pairs$i],
    end_station      = nm[pairs$j],
    end_crs          = cr[pairs$j],
    run_km           = round(run_km, 2),
    access_km        = round(access_km, 2),
    total_km         = round(total_km, 2),
    ascent_m         = round(rel[, "ascent_m"]),
    descent_m        = round(rel[, "descent_m"]),
    est_time_h       = round(estimate_time(total_km, rel[, "ascent_m"],
                                           flat_pace_min_km), 2),
    chainage_start_m = ch[pairs$i],
    chainage_end_m   = ch[pairs$j],
    stringsAsFactors = FALSE
  )
  
  out <- out[order(abs(out$total_km - target_km)), ]
  rownames(out) <- NULL
  message("Candidate sections: ", nrow(out))
  out
}


#' Return the route points belonging to one section (for plotting or export)
segment_points <- function(route_pts, seg_row) {
  route_pts[route_pts$chainage_m >= seg_row$chainage_start_m &
              route_pts$chainage_m <= seg_row$chainage_end_m, ]
}


# ---------------------------------------------------------------------------
# EXAMPLE USE
# ---------------------------------------------------------------------------
if (FALSE) {
  
  route    <- read_route(file.choose())          # no resampling needed
  stations <- load_stations(route, buffer_m = 5000)
  near     <- snap_stations(stations, route, max_access_m = 5000)
  
  segs <- build_segments(near, route, target_km = 50, tol_km = 5)
  head(segs[, c("start_station", "end_station", "run_km",
                "total_km", "ascent_m", "est_time_h")], 20)
  
  # quick visual check of the best-matching section
  plot(sf::st_geometry(route), col = "grey80")
  plot(sf::st_geometry(segment_points(route, segs[1, ])),
       col = "red", add = TRUE)
  plot(sf::st_geometry(near), col = "blue", pch = 19, add = TRUE)
  xy <- sf::st_coordinates(near)
  text(xy[, 1], xy[, 2],
       labels = paste0(near$name, " (", near$crs_code, ")"),
       cex = 0.75, pos = 4, font = 2)
  
  
  ###PLOT STATIONS
  getwd()
  
  pdf('T2T.pdf',onefile=TRUE)
  for (i in 1:dim(segs)[1]){
  s <- segs[i, ]
  ends <- near[near$chainage_m %in% c(s$chainage_start_m, s$chainage_end_m), ]
  
  plot(sf::st_geometry(route), col = "grey80")
  plot(sf::st_geometry(segment_points(route, s)), col = "red", add = TRUE)
  plot(sf::st_geometry(near), col = "blue", pch = 19, add = TRUE)
  plot(sf::st_geometry(ends), col = "black", pch = 19, cex = 1.2, add = TRUE)

  
  xy <- sf::st_coordinates(ends)
  text(xy[, 1], xy[, 2],
       labels = paste0(ends$name, " (", ends$crs_code, ")"),
       cex = 0.75, pos = 4, font = 2)
  
  title(main = paste0(s$start_station, " to ", s$end_station, ": ",
                      s$total_km, " km, ", s$ascent_m, " m ascent"))
  }
  
  dev.off()
}